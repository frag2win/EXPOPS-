"""Atomic, owner-scoped persistence for controlled experiment executions."""

import hashlib
import hmac
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    ExperimentPlanDecisionRecord,
    ExperimentPlanExecutionAuditRecord,
    ExperimentPlanExecutionRecord,
    ExperimentPlanRecord,
    ExperimentPlanVersionRecord,
)
from app.db.runtime import transaction_scope
from app.domain.experiments.decision_models import DecisionType
from app.domain.experiments.execution_models import (
    ExecutionAuditEventType,
    ExecutionAuditResponse,
    ExecutionStatus,
    ExperimentPlanExecutionResponse,
    TERMINAL_EXECUTION_STATUSES,
)
from app.domain.identity import Principal
from app.persistence.experiment_decisions import idempotency_reference
from app.persistence.experiment_plans import (
    LEGACY_OWNER_SUBJECT,
    PlanIntegrityError,
    canonical_json,
    verify_record_hash,
)

_ALLOWED_TRANSITIONS: dict[ExecutionStatus, frozenset[ExecutionStatus]] = {
    ExecutionStatus.PENDING: frozenset({ExecutionStatus.IN_PROGRESS, ExecutionStatus.FAILED}),
    ExecutionStatus.IN_PROGRESS: frozenset({
        ExecutionStatus.SUCCEEDED,
        ExecutionStatus.PARTIAL_FAILURE,
        ExecutionStatus.FAILED,
    }),
    ExecutionStatus.SUCCEEDED: frozenset(),
    ExecutionStatus.PARTIAL_FAILURE: frozenset(),
    ExecutionStatus.FAILED: frozenset(),
}

_STATUS_TO_AUDIT_EVENT: dict[ExecutionStatus, ExecutionAuditEventType] = {
    ExecutionStatus.PENDING: ExecutionAuditEventType.EXECUTION_CREATED,
    ExecutionStatus.IN_PROGRESS: ExecutionAuditEventType.EXECUTION_STARTED,
    ExecutionStatus.SUCCEEDED: ExecutionAuditEventType.EXECUTION_SUCCEEDED,
    ExecutionStatus.PARTIAL_FAILURE: ExecutionAuditEventType.EXECUTION_PARTIAL_FAILURE,
    ExecutionStatus.FAILED: ExecutionAuditEventType.EXECUTION_FAILED,
}


class ExecutionConflictError(Exception):
    """An execution already exists for the requested plan version."""


class ExecutionIdempotencyConflictError(Exception):
    """An idempotency key was reused with a different execution request."""


class ExecutionPlanNotFoundError(Exception):
    """The requested plan is missing or not owned by the active principal."""


class ExecutionVersionNotFoundError(Exception):
    """The requested plan version does not exist."""


class StalePlanVersionError(Exception):
    """The requested version is no longer the current plan version."""


class ExecutionApprovalRequiredError(Exception):
    """Execution requires an exact matching APPROVED decision for the plan version."""


class ExecutionNotFoundError(Exception):
    """The requested execution is missing or not owned by the active principal."""


class InvalidExecutionTransitionError(Exception):
    """The requested execution state transition is not permitted."""


def execution_request_hash(
    plan_id: UUID,
    plan_version: int,
    decision_id: UUID,
    content_hash: str,
) -> str:
    payload = {
        "plan_id": str(plan_id),
        "plan_version": plan_version,
        "decision_id": str(decision_id),
        "content_hash": content_hash,
    }
    return hashlib.sha256(canonical_json(payload)).hexdigest()


def execution_audit_hash(audit: ExperimentPlanExecutionAuditRecord) -> str:
    payload = {
        "format": 1,
        "id": str(audit.id),
        "execution_id": str(audit.execution_id),
        "plan_id": str(audit.plan_id),
        "plan_version": audit.plan_version,
        "decision_id": str(audit.decision_id),
        "event_type": audit.event_type,
        "from_status": audit.from_status,
        "to_status": audit.to_status,
        "actor_subject": audit.actor_subject,
        "occurred_at": _utc_isoformat(audit.occurred_at),
        "content_hash": audit.content_hash,
        "idempotency_reference": audit.idempotency_reference,
        "metadata": audit.metadata_json,
    }
    return hashlib.sha256(canonical_json(payload)).hexdigest()


def _utc_isoformat(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def _normalize_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _verify_execution_bundle(
    execution: ExperimentPlanExecutionRecord,
    audits: list[ExperimentPlanExecutionAuditRecord],
    version: ExperimentPlanVersionRecord,
    decision: ExperimentPlanDecisionRecord,
) -> None:
    verify_record_hash(version)
    if not hmac.compare_digest(execution.content_hash, version.content_hash):
        raise PlanIntegrityError("Execution content hash does not match the stored plan version.")
    if (
        execution.plan_id != version.plan_id
        or execution.plan_version != version.version
        or execution.decision_id != decision.id
        or decision.plan_id != execution.plan_id
        or decision.plan_version != execution.plan_version
        or decision.decision_type != DecisionType.APPROVED.value
        or not hmac.compare_digest(decision.content_hash, execution.content_hash)
    ):
        raise PlanIntegrityError("Execution binding does not match its approved decision.")
    try:
        status = ExecutionStatus(execution.status)
    except ValueError:
        raise PlanIntegrityError("Execution status is invalid.") from None
    expected_request_hash = execution_request_hash(
        execution.plan_id,
        execution.plan_version,
        execution.decision_id,
        execution.content_hash,
    )
    if not hmac.compare_digest(execution.request_hash, expected_request_hash):
        raise PlanIntegrityError("Execution request fingerprint is invalid.")
    if not isinstance(execution.step_results_json, list):
        raise PlanIntegrityError("Execution step results must be a list.")
    if not audits:
        raise PlanIntegrityError("Execution audit trail is missing.")

    expected_idemp_ref = idempotency_reference(execution.idempotency_key)
    for audit in audits:
        if not isinstance(audit.metadata_json, dict):
            raise PlanIntegrityError("Execution audit metadata is invalid.")
        if not hmac.compare_digest(audit.audit_hash, execution_audit_hash(audit)):
            raise PlanIntegrityError("Execution audit integrity verification failed.")
        if (
            audit.execution_id != execution.id
            or audit.plan_id != execution.plan_id
            or audit.plan_version != execution.plan_version
            or audit.decision_id != execution.decision_id
            or not hmac.compare_digest(audit.content_hash, execution.content_hash)
            or not hmac.compare_digest(audit.idempotency_reference, expected_idemp_ref)
            or audit.metadata_json.get("schema_version") != 1
            or audit.metadata_json.get("request_hash") != execution.request_hash
        ):
            raise PlanIntegrityError("Execution audit record does not match its execution.")

    if audits[-1].to_status != status.value:
        raise PlanIntegrityError("Latest execution audit event does not match execution status.")


def _execution_response(
    execution: ExperimentPlanExecutionRecord,
    audits: list[ExperimentPlanExecutionAuditRecord],
) -> ExperimentPlanExecutionResponse:
    return ExperimentPlanExecutionResponse(
        id=execution.id,
        plan_id=execution.plan_id,
        plan_version=execution.plan_version,
        decision_id=execution.decision_id,
        content_hash=execution.content_hash,
        principal_subject=execution.principal_subject,
        status=ExecutionStatus(execution.status),
        step_results=list(execution.step_results_json),
        failure_code=execution.failure_code,
        failure_message=execution.failure_message,
        created_at=_normalize_utc(execution.created_at),
        started_at=_normalize_utc(execution.started_at),
        completed_at=_normalize_utc(execution.completed_at),
        audit_trail=[
            ExecutionAuditResponse(
                id=audit.id,
                event_type=ExecutionAuditEventType(audit.event_type),
                from_status=(
                    ExecutionStatus(audit.from_status)
                    if audit.from_status is not None
                    else None
                ),
                to_status=ExecutionStatus(audit.to_status),
                actor_subject=audit.actor_subject,
                occurred_at=_normalize_utc(audit.occurred_at),
                content_hash=audit.content_hash,
                audit_hash=audit.audit_hash,
                idempotency_reference=audit.idempotency_reference,
                metadata=audit.metadata_json,
            )
            for audit in audits
        ],
    )


async def _load_execution_bundle(
    session: AsyncSession,
    *,
    principal: Principal,
    plan_id: UUID | None = None,
    execution_id: UUID | None = None,
    idempotency_key: str | None = None,
) -> tuple[
    ExperimentPlanExecutionRecord,
    list[ExperimentPlanExecutionAuditRecord],
    ExperimentPlanVersionRecord,
    ExperimentPlanDecisionRecord,
] | None:
    statement = (
        select(
            ExperimentPlanExecutionRecord,
            ExperimentPlanVersionRecord,
            ExperimentPlanDecisionRecord,
        )
        .join(
            ExperimentPlanRecord,
            ExperimentPlanRecord.id == ExperimentPlanExecutionRecord.plan_id,
        )
        .join(
            ExperimentPlanVersionRecord,
            (ExperimentPlanVersionRecord.plan_id == ExperimentPlanExecutionRecord.plan_id)
            & (ExperimentPlanVersionRecord.version == ExperimentPlanExecutionRecord.plan_version),
        )
        .join(
            ExperimentPlanDecisionRecord,
            ExperimentPlanDecisionRecord.id == ExperimentPlanExecutionRecord.decision_id,
        )
        .where(
            ExperimentPlanRecord.owner_subject.in_(
                (principal.subject, LEGACY_OWNER_SUBJECT),
            ),
        )
    )
    if plan_id is not None:
        statement = statement.where(ExperimentPlanExecutionRecord.plan_id == plan_id)
    if execution_id is not None:
        statement = statement.where(ExperimentPlanExecutionRecord.id == execution_id)
    if idempotency_key is not None:
        statement = statement.where(
            ExperimentPlanExecutionRecord.principal_subject == principal.subject,
            ExperimentPlanExecutionRecord.idempotency_key == idempotency_key,
        )
    row = (await session.execute(statement)).first()
    if row is None:
        return None
    execution, version, decision = row
    audits = list(
        (
            await session.scalars(
                select(ExperimentPlanExecutionAuditRecord)
                .where(ExperimentPlanExecutionAuditRecord.execution_id == execution.id)
                .order_by(
                    ExperimentPlanExecutionAuditRecord.occurred_at.asc(),
                    ExperimentPlanExecutionAuditRecord.id.asc(),
                )
            )
        ).all()
    )
    _verify_execution_bundle(execution, audits, version, decision)
    return execution, audits, version, decision


async def create_execution_intent(
    session_factory,
    *,
    principal: Principal,
    plan_id: UUID,
    plan_version: int,
    decision_id: UUID,
    content_hash: str,
    idempotency_key: str,
) -> tuple[ExperimentPlanExecutionResponse, bool]:
    """Persist PENDING execution intent and creation audit atomically before any external write."""
    request_hash = execution_request_hash(plan_id, plan_version, decision_id, content_hash)
    async with transaction_scope(session_factory) as session:
        identity = await session.scalar(
            select(ExperimentPlanRecord)
            .where(
                ExperimentPlanRecord.id == plan_id,
                ExperimentPlanRecord.owner_subject.in_(
                    (principal.subject, LEGACY_OWNER_SUBJECT),
                ),
            )
            .with_for_update()
        )
        if identity is None:
            raise ExecutionPlanNotFoundError()

        if session.bind is not None and session.bind.dialect.name == "postgresql":
            digest = hashlib.sha256(
                f"{principal.subject}\x00exec\x00{idempotency_key}".encode("utf-8"),
            ).digest()
            lock_left = int.from_bytes(digest[:4], "big", signed=True)
            lock_right = int.from_bytes(digest[4:8], "big", signed=True)
            await session.execute(
                select(func.pg_advisory_xact_lock(lock_left, lock_right)),
            )

        existing = await _load_execution_bundle(
            session,
            principal=principal,
            idempotency_key=idempotency_key,
        )
        if existing is not None:
            execution, audits, _, _ = existing
            if not hmac.compare_digest(execution.request_hash, request_hash):
                raise ExecutionIdempotencyConflictError(
                    "The idempotency key was already used for a different execution request.",
                )
            return _execution_response(execution, audits), True

        version = await session.get(
            ExperimentPlanVersionRecord,
            (plan_id, plan_version),
        )
        if version is None:
            raise ExecutionVersionNotFoundError()
        verify_record_hash(version)
        if not hmac.compare_digest(version.content_hash, content_hash):
            raise ExecutionApprovalRequiredError(
                "Execution content hash does not match the persisted plan version.",
            )
        if identity.current_version != plan_version:
            raise StalePlanVersionError()

        decision = await session.scalar(
            select(ExperimentPlanDecisionRecord).where(
                ExperimentPlanDecisionRecord.plan_id == plan_id,
                ExperimentPlanDecisionRecord.plan_version == plan_version,
            )
        )
        if (
            decision is None
            or decision.id != decision_id
            or decision.decision_type != DecisionType.APPROVED.value
            or not hmac.compare_digest(decision.content_hash, content_hash)
        ):
            raise ExecutionApprovalRequiredError(
                "Execution requires an exact APPROVED decision for the current plan version.",
            )

        existing_version_execution = await session.scalar(
            select(ExperimentPlanExecutionRecord).where(
                ExperimentPlanExecutionRecord.plan_id == plan_id,
                ExperimentPlanExecutionRecord.plan_version == plan_version,
            )
        )
        if existing_version_execution is not None:
            raise ExecutionConflictError(
                "An execution record already exists for this plan version.",
            )

        now = datetime.now(timezone.utc)
        execution = ExperimentPlanExecutionRecord(
            id=uuid4(),
            plan_id=plan_id,
            plan_version=plan_version,
            decision_id=decision_id,
            content_hash=version.content_hash,
            principal_subject=principal.subject,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            status=ExecutionStatus.PENDING.value,
            step_results_json=[],
            failure_code=None,
            failure_message=None,
            created_at=now,
            started_at=None,
            completed_at=None,
        )
        session.add(execution)
        await session.flush()

        audit = ExperimentPlanExecutionAuditRecord(
            id=uuid4(),
            execution_id=execution.id,
            plan_id=plan_id,
            plan_version=plan_version,
            decision_id=decision_id,
            event_type=ExecutionAuditEventType.EXECUTION_CREATED.value,
            from_status=None,
            to_status=ExecutionStatus.PENDING.value,
            actor_subject=principal.subject,
            occurred_at=now,
            content_hash=version.content_hash,
            audit_hash="",
            idempotency_reference=idempotency_reference(idempotency_key),
            metadata_json={
                "schema_version": 1,
                "request_hash": request_hash,
            },
        )
        audit.audit_hash = execution_audit_hash(audit)
        session.add(audit)
        await session.flush()
        return _execution_response(execution, [audit]), False


async def transition_execution_state(
    session_factory,
    *,
    principal: Principal,
    execution_id: UUID,
    to_status: ExecutionStatus,
    step_results: list[dict[str, Any]] | None = None,
    failure_code: str | None = None,
    failure_message: str | None = None,
) -> ExperimentPlanExecutionResponse:
    """Transition an execution state and append its audit event in one transaction."""
    async with transaction_scope(session_factory) as session:
        execution_row = await session.get(ExperimentPlanExecutionRecord, execution_id)
        if execution_row is None:
            raise ExecutionNotFoundError()

        identity = await session.scalar(
            select(ExperimentPlanRecord)
            .where(
                ExperimentPlanRecord.id == execution_row.plan_id,
                ExperimentPlanRecord.owner_subject.in_(
                    (principal.subject, LEGACY_OWNER_SUBJECT),
                ),
            )
            .with_for_update()
        )
        if identity is None:
            raise ExecutionNotFoundError()

        bundle = await _load_execution_bundle(
            session,
            principal=principal,
            execution_id=execution_id,
        )
        if bundle is None:
            raise ExecutionNotFoundError()
        execution, audits, _, _ = bundle

        from_status = ExecutionStatus(execution.status)
        if to_status not in _ALLOWED_TRANSITIONS[from_status]:
            raise InvalidExecutionTransitionError(
                f"Cannot transition execution from {from_status.value} to {to_status.value}.",
            )

        if to_status in {ExecutionStatus.FAILED, ExecutionStatus.PARTIAL_FAILURE}:
            if not failure_code or not failure_code.strip():
                raise InvalidExecutionTransitionError(
                    "A non-empty failure_code is required for failed executions.",
                )
        elif failure_code is not None or failure_message is not None:
            raise InvalidExecutionTransitionError(
                "failure_code and failure_message are only permitted for failure states.",
            )

        now = datetime.now(timezone.utc)
        execution.status = to_status.value
        if to_status == ExecutionStatus.IN_PROGRESS:
            execution.started_at = now
        if to_status in TERMINAL_EXECUTION_STATUSES:
            execution.completed_at = now
        if step_results is not None:
            execution.step_results_json = list(step_results)
        if to_status in {ExecutionStatus.FAILED, ExecutionStatus.PARTIAL_FAILURE}:
            execution.failure_code = failure_code.strip()
            execution.failure_message = failure_message

        audit = ExperimentPlanExecutionAuditRecord(
            id=uuid4(),
            execution_id=execution.id,
            plan_id=execution.plan_id,
            plan_version=execution.plan_version,
            decision_id=execution.decision_id,
            event_type=_STATUS_TO_AUDIT_EVENT[to_status].value,
            from_status=from_status.value,
            to_status=to_status.value,
            actor_subject=principal.subject,
            occurred_at=now,
            content_hash=execution.content_hash,
            audit_hash="",
            idempotency_reference=idempotency_reference(execution.idempotency_key),
            metadata_json={
                "schema_version": 1,
                "request_hash": execution.request_hash,
                "step_count": len(execution.step_results_json),
            },
        )
        audit.audit_hash = execution_audit_hash(audit)
        session.add(audit)
        await session.flush()
        return _execution_response(execution, [*audits, audit])


async def get_execution(
    session: AsyncSession,
    plan_id: UUID,
    execution_id: UUID,
    principal: Principal,
) -> ExperimentPlanExecutionResponse | None:
    bundle = await _load_execution_bundle(
        session,
        principal=principal,
        plan_id=plan_id,
        execution_id=execution_id,
    )
    if bundle is None:
        return None
    execution, audits, _, _ = bundle
    return _execution_response(execution, audits)
