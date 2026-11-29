from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.db.base import Base
import app.db.models  # noqa: F401
from app.domain.experiments.decision_models import DecisionType
from app.domain.experiments.execution_models import ExecutionStatus
from app.domain.experiments.models import (
    ExperimentPlan,
    ExperimentPlanResponse,
    ExperimentSpecification,
    ExternalPrerequisite,
    PlanReadiness,
    ReadinessStatus,
    ValidationReport,
)
from app.domain.identity import Principal
from app.persistence.experiment_decisions import (
    build_revalidation_snapshot,
    record_plan_decision,
    rejection_revalidation_snapshot,
)
from app.persistence.experiment_executions import (
    ExecutionApprovalRequiredError,
    ExecutionConflictError,
    ExecutionIdempotencyConflictError,
    ExecutionPlanNotFoundError,
    InvalidExecutionTransitionError,
    create_execution_intent,
    get_execution,
    transition_execution_state,
)
from app.persistence.experiment_plans import create_plan


@pytest.fixture
async def sqlite_session_factory():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _configure_sqlite(dbapi_connection, _connection_record):
        dbapi_connection.create_function(
            "btrim", 1, lambda value: value.strip() if value is not None else None,
        )
        dbapi_connection.create_function(
            "pg_advisory_xact_lock", 2, lambda _left, _right: None,
        )
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    try:
        yield factory
    finally:
        await engine.dispose()


def _approvable_plan_and_report(name: str = "M5.1 test") -> tuple[ExperimentPlanResponse, ValidationReport]:
    specification = ExperimentSpecification.model_validate({
        "name": name,
        "description": "Test-only approvable specification.",
        "hypothesis": "Treatment improves purchases.",
        "project": "project-id",
        "environment": "environment-id",
        "feature_key": "checkout_simplified",
        "variants": [
            {"key": "control", "role": "control", "value": False, "allocation": "50"},
            {"key": "treatment", "role": "treatment", "value": True, "allocation": "50"},
        ],
        "primary_metric": {
            "name": "Purchases",
            "event_name": "purchase_completed",
            "aggregation": "occurrence",
            "direction": "up",
        },
        "instrumentation": {
            "sdk_readiness": "ready",
            "sdk_evidence": "Unit test fixture",
            "exposure_identity_strategy": "stable_user_id",
            "conversion_identity_strategy": "stable_user_id",
            "exposure_event_requirement": "Emit exposure",
            "conversion_event_name": "purchase_completed",
        },
    })
    prerequisites = [
        ExternalPrerequisite(
            name=prereq,
            status=ReadinessStatus.AVAILABLE,
            source="unit-test",
            message=f"{prereq} available",
            evidence=f"{prereq}-evidence",
            independently_verified=True,
        )
        for prereq in (
            "project",
            "environment",
            "feature",
            "feature_experiment_support",
            "warehouse",
        )
    ]
    report = ValidationReport(
        overall_status=PlanReadiness.READY_FOR_REVIEW,
        summary="Ready for review.",
        specification=specification,
        external_prerequisites=prerequisites,
    )
    return (
        ExperimentPlanResponse(
            plan=ExperimentPlan(summary="Persisted proposal.", specification=specification),
            validation=report,
        ),
        report,
    )


async def _create_approved_plan(factory, owner: str = "owner-a"):
    principal = Principal(subject=owner)
    plan_response, report = _approvable_plan_and_report()
    async with factory() as session:
        async with session.begin():
            identity, version = await create_plan(session, principal, plan_response)
    revalidation = build_revalidation_snapshot(
        identity.id, version.version, version.content_hash, report,
    )
    decision, _ = await record_plan_decision(
        factory,
        principal=principal,
        plan_id=identity.id,
        plan_version=version.version,
        content_hash=version.content_hash,
        decision_type=DecisionType.APPROVED,
        idempotency_key=f"approve-{uuid4().hex}",
        revalidation=revalidation,
    )
    return principal, identity, version, decision


async def test_execution_creation_replay_idempotency_and_ownership(sqlite_session_factory):
    principal, identity, version, decision = await _create_approved_plan(sqlite_session_factory)

    created, was_idempotent = await create_execution_intent(
        sqlite_session_factory,
        principal=principal,
        plan_id=identity.id,
        plan_version=version.version,
        decision_id=decision.id,
        content_hash=version.content_hash,
        idempotency_key="exec-key-1",
    )
    assert was_idempotent is False
    assert created.status == ExecutionStatus.PENDING
    assert len(created.audit_trail) == 1
    assert created.audit_trail[0].to_status == ExecutionStatus.PENDING

    replay, was_idempotent = await create_execution_intent(
        sqlite_session_factory,
        principal=principal,
        plan_id=identity.id,
        plan_version=version.version,
        decision_id=decision.id,
        content_hash=version.content_hash,
        idempotency_key="exec-key-1",
    )
    assert was_idempotent is True
    assert replay.id == created.id

    with pytest.raises(ExecutionIdempotencyConflictError):
        await create_execution_intent(
            sqlite_session_factory,
            principal=principal,
            plan_id=identity.id,
            plan_version=version.version,
            decision_id=decision.id,
            content_hash="0" * 64,
            idempotency_key="exec-key-1",
        )

    with pytest.raises(ExecutionConflictError):
        await create_execution_intent(
            sqlite_session_factory,
            principal=principal,
            plan_id=identity.id,
            plan_version=version.version,
            decision_id=decision.id,
            content_hash=version.content_hash,
            idempotency_key="exec-key-2",
        )

    foreign = Principal(subject="foreign-owner")
    with pytest.raises(ExecutionPlanNotFoundError):
        await create_execution_intent(
            sqlite_session_factory,
            principal=foreign,
            plan_id=identity.id,
            plan_version=version.version,
            decision_id=decision.id,
            content_hash=version.content_hash,
            idempotency_key="foreign-key",
        )
    async with sqlite_session_factory() as session:
        assert await get_execution(session, identity.id, created.id, foreign) is None
        own = await get_execution(session, identity.id, created.id, principal)
        assert own is not None and own.id == created.id


async def test_execution_rejects_missing_rejected_or_mismatched_approval(sqlite_session_factory):
    principal = Principal(subject="owner-b")
    plan_response, _ = _approvable_plan_and_report()
    async with sqlite_session_factory() as session:
        async with session.begin():
            identity, version = await create_plan(session, principal, plan_response)

    with pytest.raises(ExecutionApprovalRequiredError):
        await create_execution_intent(
            sqlite_session_factory,
            principal=principal,
            plan_id=identity.id,
            plan_version=version.version,
            decision_id=uuid4(),
            content_hash=version.content_hash,
            idempotency_key="no-approval",
        )

    rejection, _ = await record_plan_decision(
        sqlite_session_factory,
        principal=principal,
        plan_id=identity.id,
        plan_version=version.version,
        content_hash=version.content_hash,
        decision_type=DecisionType.REJECTED,
        idempotency_key="reject-1",
        revalidation=rejection_revalidation_snapshot(
            identity.id, version.version, version.content_hash,
        ),
        rejection_reason="Not ready.",
    )
    with pytest.raises(ExecutionApprovalRequiredError):
        await create_execution_intent(
            sqlite_session_factory,
            principal=principal,
            plan_id=identity.id,
            plan_version=version.version,
            decision_id=rejection.id,
            content_hash=version.content_hash,
            idempotency_key="rejected-exec",
        )

    _, app_id, app_ver, app_dec = await _create_approved_plan(sqlite_session_factory, owner="owner-c")
    with pytest.raises(ExecutionApprovalRequiredError):
        await create_execution_intent(
            sqlite_session_factory,
            principal=Principal(subject="owner-c"),
            plan_id=app_id.id,
            plan_version=app_ver.version,
            decision_id=app_dec.id,
            content_hash="f" * 64,
            idempotency_key="bad-hash",
        )


async def test_execution_state_transitions_and_terminal_blocks(sqlite_session_factory):
    principal, identity, version, decision = await _create_approved_plan(sqlite_session_factory)
    created, _ = await create_execution_intent(
        sqlite_session_factory,
        principal=principal,
        plan_id=identity.id,
        plan_version=version.version,
        decision_id=decision.id,
        content_hash=version.content_hash,
        idempotency_key="exec-trans-1",
    )

    with pytest.raises(InvalidExecutionTransitionError):
        await transition_execution_state(
            sqlite_session_factory,
            principal=principal,
            execution_id=created.id,
            to_status=ExecutionStatus.SUCCEEDED,
        )

    started = await transition_execution_state(
        sqlite_session_factory,
        principal=principal,
        execution_id=created.id,
        to_status=ExecutionStatus.IN_PROGRESS,
    )
    assert started.status == ExecutionStatus.IN_PROGRESS
    assert len(started.audit_trail) == 2

    # Interrupted IN_PROGRESS blocks any new execution attempt for the same version
    with pytest.raises(ExecutionConflictError):
        await create_execution_intent(
            sqlite_session_factory,
            principal=principal,
            plan_id=identity.id,
            plan_version=version.version,
            decision_id=decision.id,
            content_hash=version.content_hash,
            idempotency_key="exec-trans-retry",
        )

    with pytest.raises(InvalidExecutionTransitionError):
        await transition_execution_state(
            sqlite_session_factory,
            principal=principal,
            execution_id=created.id,
            to_status=ExecutionStatus.PENDING,
        )

    succeeded = await transition_execution_state(
        sqlite_session_factory,
        principal=principal,
        execution_id=created.id,
        to_status=ExecutionStatus.SUCCEEDED,
        step_results=[{"step": "create_option", "verified": True}],
    )
    assert succeeded.status == ExecutionStatus.SUCCEEDED
    assert len(succeeded.audit_trail) == 3

    with pytest.raises(InvalidExecutionTransitionError):
        await transition_execution_state(
            sqlite_session_factory,
            principal=principal,
            execution_id=created.id,
            to_status=ExecutionStatus.FAILED,
            failure_code="LATE_FAIL",
        )


async def test_failed_and_partial_failure_cannot_be_retried(sqlite_session_factory):
    for status_target, code in (
        (ExecutionStatus.FAILED, "REVALIDATION_FAILED"),
        (ExecutionStatus.PARTIAL_FAILURE, "STEP_2_FAILED"),
    ):
        principal, identity, version, decision = await _create_approved_plan(
            sqlite_session_factory, owner=f"owner-{status_target.value}",
        )
        created, _ = await create_execution_intent(
            sqlite_session_factory,
            principal=principal,
            plan_id=identity.id,
            plan_version=version.version,
            decision_id=decision.id,
            content_hash=version.content_hash,
            idempotency_key=f"exec-{status_target.value}",
        )
        if status_target == ExecutionStatus.PARTIAL_FAILURE:
            await transition_execution_state(
                sqlite_session_factory,
                principal=principal,
                execution_id=created.id,
                to_status=ExecutionStatus.IN_PROGRESS,
            )
        terminal = await transition_execution_state(
            sqlite_session_factory,
            principal=principal,
            execution_id=created.id,
            to_status=status_target,
            failure_code=code,
            failure_message="Sanitized failure.",
        )
        assert terminal.status == status_target
        with pytest.raises(ExecutionConflictError):
            await create_execution_intent(
                sqlite_session_factory,
                principal=principal,
                plan_id=identity.id,
                plan_version=version.version,
                decision_id=decision.id,
                content_hash=version.content_hash,
                idempotency_key=f"retry-{status_target.value}",
            )


def test_m5_1_migration_downgrade_is_forward_only():
    migration_path = (
        Path(__file__).resolve().parents[1]
        / "migrations"
        / "versions"
        / "m5_1_execution_persistence.py"
    )
    spec = spec_from_file_location("m5_1_execution_persistence", migration_path)
    module = module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    assert module.revision == "m5_1_executions"
    assert module.down_revision == "m4_5_decisions"
    with pytest.raises(RuntimeError, match="immutable"):
        module.downgrade()
