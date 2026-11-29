"""Controlled execution workflow orchestrating approval, persistence, and Flagsmith writes."""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from pydantic import ValidationError

from app.db.runtime import session_scope
from app.domain.experiments.execution_models import (
    ExecutionStatus,
    ExperimentPlanExecutionResponse,
)
from app.domain.experiments.models import (
    ExperimentSpecification,
    ResolvedFeature,
    ResolvedProject,
    VariantSpecification,
)
from app.domain.identity import Principal
from app.integrations.flagsmith.adapter import FlagsmithAdapter
from app.integrations.flagsmith.exceptions import (
    FlagsmithConfigurationError,
    FlagsmithError,
)
from app.integrations.flagsmith.write_adapter import (
    FlagsmithWriteAdapter,
    MultivariateOptionWriteRequest,
    WriteVerificationOutcome,
)
from app.persistence.experiment_decisions import (
    RevalidationOutcome,
    build_revalidation_snapshot,
)
from app.persistence.experiment_executions import (
    create_execution_intent,
    transition_execution_state,
)
from app.persistence.experiment_plans import PlanIntegrityError, get_plan_version
from app.services.experiment_planning import ExperimentPlanningService


class UnsupportedExecutionOperationError(Exception):
    """The approved plan requires an operation not supported by the M5.2 allowlist."""


@dataclass(frozen=True)
class PlannedOptionStep:
    key: str
    request: MultivariateOptionWriteRequest | None
    already_matched_option_id: str | None = None


def _variant_value_type(value: object) -> Literal["boolean", "integer", "string"]:
    if type(value) is bool:
        return "boolean"
    if type(value) is int:
        return "integer"
    if type(value) is str:
        return "string"
    raise UnsupportedExecutionOperationError(
        "Flagsmith multivariate options only support boolean, integer, or string values.",
    )


def plan_multivariate_option_steps(
    specification: ExperimentSpecification,
    resolved_project: ResolvedProject | None,
    resolved_feature: ResolvedFeature | None,
) -> list[PlannedOptionStep]:
    """Deterministically map an approved specification to allowlisted M5.2 option steps."""
    if resolved_project is None or resolved_feature is None:
        raise UnsupportedExecutionOperationError(
            "Execution requires a verified Flagsmith project and feature.",
        )
    variants: list[VariantSpecification] = list(specification.variants or [])
    if not variants:
        raise UnsupportedExecutionOperationError(
            "Execution requires at least one configured variant.",
        )

    existing_by_key = {
        option.key: option
        for option in (resolved_feature.multivariate_options or [])
        if option.key is not None
    }
    steps: list[PlannedOptionStep] = []
    for variant in variants:
        if not variant.key or variant.value is None or variant.allocation is None:
            raise UnsupportedExecutionOperationError(
                "Each executed variant requires an explicit key, value, and allocation.",
            )
        value_type = _variant_value_type(variant.value)
        existing = existing_by_key.get(variant.key)
        if existing is None:
            steps.append(
                PlannedOptionStep(
                    key=variant.key,
                    request=MultivariateOptionWriteRequest(
                        operation="create_multivariate_option",
                        project_id=resolved_project.id,
                        feature_id=resolved_feature.id,
                        key=variant.key,
                        value_type=value_type,
                        value=variant.value,
                        default_allocation=variant.allocation,
                    ),
                )
            )
        elif (
            existing.value_type == value_type
            and type(existing.value) is type(variant.value)
            and existing.value == variant.value
            and existing.default_allocation == variant.allocation
        ):
            steps.append(
                PlannedOptionStep(
                    key=variant.key,
                    request=None,
                    already_matched_option_id=existing.id,
                )
            )
        else:
            steps.append(
                PlannedOptionStep(
                    key=variant.key,
                    request=MultivariateOptionWriteRequest(
                        operation="update_multivariate_option",
                        project_id=resolved_project.id,
                        feature_id=resolved_feature.id,
                        option_id=existing.id,
                        key=variant.key,
                        value_type=value_type,
                        value=variant.value,
                        default_allocation=variant.allocation,
                    ),
                )
            )
    return steps


class ExperimentExecutionService:
    """Explicit, approval-bound execution workflow with strict DB transaction boundaries."""

    def __init__(
        self,
        session_factory,
        read_adapter: FlagsmithAdapter,
        write_adapter: FlagsmithWriteAdapter,
    ) -> None:
        self.session_factory = session_factory
        self.read_adapter = read_adapter
        self.write_adapter = write_adapter

    async def execute(
        self,
        *,
        principal: Principal,
        plan_id: UUID,
        plan_version: int,
        decision_id: UUID,
        content_hash: str,
        idempotency_key: str,
    ) -> tuple[ExperimentPlanExecutionResponse, bool]:
        if not self.write_adapter.configured:
            raise FlagsmithConfigurationError(
                "Flagsmith write credentials are not configured",
            )

        # 1. Persist PENDING intent & creation audit in Transaction 1 (or return idempotent replay)
        execution, was_idempotent = await create_execution_intent(
            self.session_factory,
            principal=principal,
            plan_id=plan_id,
            plan_version=plan_version,
            decision_id=decision_id,
            content_hash=content_hash,
            idempotency_key=idempotency_key,
        )
        if was_idempotent:
            return execution, True

        # Load stored specification in a short read-only session
        async with session_scope(self.session_factory) as session:
            loaded = await get_plan_version(session, plan_id, plan_version, principal)
        if loaded is None:
            raise PlanIntegrityError("Persisted plan version could not be reloaded for execution.")
        _, version_record = loaded
        try:
            specification = ExperimentSpecification.model_validate(
                version_record.specification_json,
            )
        except ValidationError:
            raise PlanIntegrityError("Stored plan specification is invalid.") from None

        # 2. Live read-only Flagsmith revalidation OUTSIDE any database transaction
        try:
            planning = await ExperimentPlanningService(self.read_adapter).plan(specification)
            revalidation = build_revalidation_snapshot(
                plan_id,
                plan_version,
                content_hash,
                planning.validation,
            )
            if revalidation.outcome != RevalidationOutcome.PASSED:
                failed = await transition_execution_state(
                    self.session_factory,
                    principal=principal,
                    execution_id=execution.id,
                    to_status=ExecutionStatus.FAILED,
                    failure_code="PRE_EXECUTION_REVALIDATION_FAILED",
                    failure_message="Live Flagsmith revalidation did not pass before execution.",
                )
                return failed, False
            steps = plan_multivariate_option_steps(
                specification,
                planning.plan.resolved_project,
                planning.plan.resolved_feature,
            )
        except UnsupportedExecutionOperationError as error:
            failed = await transition_execution_state(
                self.session_factory,
                principal=principal,
                execution_id=execution.id,
                to_status=ExecutionStatus.FAILED,
                failure_code="UNSUPPORTED_EXECUTION_OPERATION",
                failure_message=str(error),
            )
            return failed, False
        except FlagsmithError:
            failed = await transition_execution_state(
                self.session_factory,
                principal=principal,
                execution_id=execution.id,
                to_status=ExecutionStatus.FAILED,
                failure_code="PRE_EXECUTION_REVALIDATION_UNAVAILABLE",
                failure_message="Live Flagsmith revalidation could not be completed.",
            )
            return failed, False

        # 3. Persist IN_PROGRESS & audit in Transaction 2 before any external write
        await transition_execution_state(
            self.session_factory,
            principal=principal,
            execution_id=execution.id,
            to_status=ExecutionStatus.IN_PROGRESS,
        )

        # 4. Execute allowlisted Flagsmith writes + GET verification OUTSIDE DB transaction
        step_results: list[dict[str, object]] = []
        any_write_attempted = False
        failure_status: ExecutionStatus | None = None
        failure_code: str | None = None
        failure_message: str | None = None

        for step in steps:
            if step.request is None:
                step_results.append({
                    "key": step.key,
                    "operation": "already_matched",
                    "option_id": step.already_matched_option_id,
                    "outcome": WriteVerificationOutcome.VERIFIED.value,
                    "verified": True,
                })
                continue

            try:
                verification = await self.write_adapter.apply_multivariate_option(step.request)
            except FlagsmithError as error:
                step_results.append({
                    "key": step.key,
                    "operation": step.request.operation,
                    "option_id": step.request.option_id,
                    "outcome": WriteVerificationOutcome.UNCERTAIN.value,
                    "verified": False,
                    "message": str(error),
                })
                failure_status = (
                    ExecutionStatus.PARTIAL_FAILURE
                    if any_write_attempted
                    else ExecutionStatus.FAILED
                )
                failure_code = error.code
                failure_message = str(error)
                break

            any_write_attempted = True
            step_results.append({
                "key": step.key,
                "operation": verification.operation,
                "option_id": verification.option_id,
                "outcome": verification.outcome.value,
                "verified": verification.verified,
                "message": verification.message,
            })
            if verification.outcome != WriteVerificationOutcome.VERIFIED:
                failure_status = ExecutionStatus.PARTIAL_FAILURE
                failure_code = (
                    "FLAGSMITH_WRITE_UNCERTAIN"
                    if verification.outcome == WriteVerificationOutcome.UNCERTAIN
                    else "FLAGSMITH_VERIFICATION_MISMATCH"
                )
                failure_message = verification.message
                break

        # 5. Persist terminal state & audit in Transaction 3
        if failure_status is not None:
            finalized = await transition_execution_state(
                self.session_factory,
                principal=principal,
                execution_id=execution.id,
                to_status=failure_status,
                step_results=step_results,
                failure_code=failure_code,
                failure_message=failure_message,
            )
            return finalized, False

        succeeded = await transition_execution_state(
            self.session_factory,
            principal=principal,
            execution_id=execution.id,
            to_status=ExecutionStatus.SUCCEEDED,
            step_results=step_results,
        )
        return succeeded, False
