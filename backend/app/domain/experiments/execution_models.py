"""Typed models for controlled experiment execution persistence."""

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import Field, StrictStr

from app.domain.experiments.models import DomainModel


class ExecutionStatus(StrEnum):
    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    SUCCEEDED = "SUCCEEDED"
    PARTIAL_FAILURE = "PARTIAL_FAILURE"
    FAILED = "FAILED"


TERMINAL_EXECUTION_STATUSES = frozenset({
    ExecutionStatus.SUCCEEDED,
    ExecutionStatus.PARTIAL_FAILURE,
    ExecutionStatus.FAILED,
})


class ExecutionAuditEventType(StrEnum):
    EXECUTION_CREATED = "EXECUTION_CREATED"
    EXECUTION_STARTED = "EXECUTION_STARTED"
    EXECUTION_SUCCEEDED = "EXECUTION_SUCCEEDED"
    EXECUTION_PARTIAL_FAILURE = "EXECUTION_PARTIAL_FAILURE"
    EXECUTION_FAILED = "EXECUTION_FAILED"


class ExecutePlanRequest(DomainModel):
    decision_id: UUID
    content_hash: StrictStr = Field(min_length=64, max_length=64)


class ExecutionAuditResponse(DomainModel):
    id: UUID
    event_type: ExecutionAuditEventType
    from_status: ExecutionStatus | None = None
    to_status: ExecutionStatus
    actor_subject: StrictStr
    occurred_at: datetime
    content_hash: StrictStr
    audit_hash: StrictStr
    idempotency_reference: StrictStr
    metadata: dict[str, Any]


class ExperimentPlanExecutionResponse(DomainModel):
    id: UUID
    plan_id: UUID
    plan_version: int = Field(ge=1)
    decision_id: UUID
    content_hash: StrictStr
    principal_subject: StrictStr
    status: ExecutionStatus
    step_results: list[dict[str, Any]] = Field(default_factory=list)
    failure_code: StrictStr | None = None
    failure_message: StrictStr | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    audit_trail: list[ExecutionAuditResponse] = Field(default_factory=list)
