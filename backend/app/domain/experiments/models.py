"""Typed input, inspection and report models for experiment planning."""

from decimal import Decimal
from enum import StrEnum
import math
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)


MAX_VARIANT_COUNT = 20
MAX_METRIC_COUNT = 20
MAX_EVENT_COUNT = 20
MAX_EXPERIMENT_NAME_LENGTH = 200
MAX_HYPOTHESIS_LENGTH = 2_000
MAX_DESCRIPTION_LENGTH = 4_000
MAX_IDENTIFIER_LENGTH = 255
MAX_METRIC_NAME_LENGTH = 200
MAX_EVENT_NAME_LENGTH = 255
MAX_NESTED_TEXT_LENGTH = 1_000
MAX_INSTRUMENTATION_EVIDENCE_LENGTH = 4_000
MAX_ALLOCATION_DIGITS = 32
MAX_ALLOCATION_DECIMAL_PLACES = 24
MAX_VARIANT_INTEGER_DIGITS = 15
MAX_VARIANT_INTEGER_MAGNITUDE = 10**MAX_VARIANT_INTEGER_DIGITS - 1
JsonString = StrictStr
JsonScalar = StrictBool | StrictInt | StrictFloat | StrictStr
BoundedJsonInteger = Annotated[
    StrictInt,
    Field(
        ge=-MAX_VARIANT_INTEGER_MAGNITUDE,
        le=MAX_VARIANT_INTEGER_MAGNITUDE,
    ),
]
BoundedJsonString = Annotated[StrictStr, Field(max_length=MAX_NESTED_TEXT_LENGTH)]
FiniteStrictFloat = Annotated[StrictFloat, Field(allow_inf_nan=False)]
BoundedJsonScalar = StrictBool | BoundedJsonInteger | FiniteStrictFloat | BoundedJsonString


class DomainModel(BaseModel):
    """Reject unknown fields so planning input is never silently rewritten."""

    model_config = ConfigDict(extra="forbid")


class ReadinessValue(StrEnum):
    READY = "ready"
    NOT_READY = "not_ready"
    UNKNOWN = "unknown"


class VariantRole(StrEnum):
    CONTROL = "control"
    TREATMENT = "treatment"


class ReadinessStatus(StrEnum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


class PlanReadiness(StrEnum):
    INVALID = "INVALID"
    NEEDS_INPUT = "NEEDS_INPUT"
    BLOCKED = "BLOCKED"
    READY_FOR_REVIEW = "READY_FOR_REVIEW"


class CheckStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    UNKNOWN = "unknown"
    WARNING = "warning"


class MetricSpecification(DomainModel):
    """A metric definition supplied for review, not sent to Flagsmith."""

    name: StrictStr | None = None
    event_name: StrictStr | None = None
    aggregation: StrictStr | None = None
    direction: StrictStr | None = None


class VariantSpecification(DomainModel):
    """One desired experiment arm. Percentages remain Decimal for exact sums."""

    key: StrictStr | None = None
    role: VariantRole | None = None
    value: JsonScalar | None = None
    allocation: Decimal | None = None


class InstrumentationSpecification(DomainModel):
    """Operator-supplied instrumentation details; the service cannot inspect app code."""

    sdk_readiness: ReadinessValue = ReadinessValue.UNKNOWN
    sdk_evidence: StrictStr | None = None
    exposure_identity_strategy: StrictStr | None = None
    conversion_identity_strategy: StrictStr | None = None
    exposure_event_requirement: StrictStr | None = None
    conversion_event_name: StrictStr | None = None


class ExperimentSpecification(DomainModel):
    """Structured experiment intent; absent fields are preserved as missing input."""

    name: StrictStr | None = None
    description: StrictStr | None = None
    hypothesis: StrictStr | None = None
    project: StrictStr | None = None
    environment: StrictStr | None = None
    feature_key: StrictStr | None = None
    feature_id: StrictStr | None = None
    variants: list[VariantSpecification] | None = None
    primary_metric: MetricSpecification | None = None
    secondary_metrics: list[MetricSpecification] = Field(default_factory=list)
    instrumentation: InstrumentationSpecification = Field(
        default_factory=InstrumentationSpecification
    )


class BoundedMetricSpecification(MetricSpecification):
    """Metric fields accepted from new callers, with explicit resource limits."""

    name: StrictStr | None = Field(default=None, max_length=MAX_METRIC_NAME_LENGTH)
    event_name: StrictStr | None = Field(default=None, max_length=MAX_EVENT_NAME_LENGTH)
    aggregation: StrictStr | None = Field(default=None, max_length=64)
    direction: StrictStr | None = Field(default=None, max_length=32)


class BoundedVariantSpecification(VariantSpecification):
    """Variant fields accepted from new callers, with explicit resource limits."""

    key: StrictStr | None = Field(default=None, max_length=MAX_IDENTIFIER_LENGTH)
    value: BoundedJsonScalar | None = None
    allocation: Decimal | None = Field(
        default=None,
        max_digits=MAX_ALLOCATION_DIGITS,
        decimal_places=MAX_ALLOCATION_DECIMAL_PLACES,
    )

    @field_validator("value", mode="before")
    @classmethod
    def integer_value_must_fit_magnitude_bound(cls, value: object) -> object:
        if type(value) is int and abs(value) > MAX_VARIANT_INTEGER_MAGNITUDE:
            raise ValueError(
                f"integer variant values may contain at most {MAX_VARIANT_INTEGER_DIGITS} digits"
            )
        return value


class BoundedInstrumentationSpecification(InstrumentationSpecification):
    """Instrumentation fields accepted from new callers, with explicit limits."""

    sdk_evidence: StrictStr | None = Field(
        default=None,
        max_length=MAX_INSTRUMENTATION_EVIDENCE_LENGTH,
    )
    exposure_identity_strategy: StrictStr | None = Field(
        default=None,
        max_length=MAX_NESTED_TEXT_LENGTH,
    )
    conversion_identity_strategy: StrictStr | None = Field(
        default=None,
        max_length=MAX_NESTED_TEXT_LENGTH,
    )
    exposure_event_requirement: StrictStr | None = Field(
        default=None,
        max_length=MAX_EVENT_NAME_LENGTH,
    )
    conversion_event_name: StrictStr | None = Field(
        default=None,
        max_length=MAX_EVENT_NAME_LENGTH,
    )


class BoundedExperimentSpecification(ExperimentSpecification):
    """Resource-bounded input model; persisted snapshots use the base model."""

    name: StrictStr | None = Field(default=None, max_length=MAX_EXPERIMENT_NAME_LENGTH)
    description: StrictStr | None = Field(default=None, max_length=MAX_DESCRIPTION_LENGTH)
    hypothesis: StrictStr | None = Field(default=None, max_length=MAX_HYPOTHESIS_LENGTH)
    project: StrictStr | None = Field(default=None, max_length=MAX_IDENTIFIER_LENGTH)
    environment: StrictStr | None = Field(default=None, max_length=MAX_IDENTIFIER_LENGTH)
    feature_key: StrictStr | None = Field(default=None, max_length=MAX_IDENTIFIER_LENGTH)
    feature_id: StrictStr | None = Field(default=None, max_length=MAX_IDENTIFIER_LENGTH)
    variants: list[BoundedVariantSpecification] | None = Field(
        default=None,
        max_length=MAX_VARIANT_COUNT,
    )
    primary_metric: BoundedMetricSpecification | None = None
    secondary_metrics: list[BoundedMetricSpecification] = Field(
        default_factory=list,
        max_length=MAX_METRIC_COUNT,
    )
    instrumentation: BoundedInstrumentationSpecification = Field(
        default_factory=BoundedInstrumentationSpecification,
    )

    @model_validator(mode="after")
    def total_metric_and_event_counts_must_be_bounded(self):
        metric_count = len(self.secondary_metrics) + int(self.primary_metric is not None)
        if metric_count > MAX_METRIC_COUNT:
            raise ValueError(f"an experiment may contain at most {MAX_METRIC_COUNT} metrics")
        metrics = ([self.primary_metric] if self.primary_metric is not None else []) + self.secondary_metrics
        event_count = sum(metric.event_name is not None for metric in metrics)
        event_count += int(self.instrumentation.exposure_event_requirement is not None)
        event_count += int(self.instrumentation.conversion_event_name is not None)
        if event_count > MAX_EVENT_COUNT:
            raise ValueError(f"an experiment may contain at most {MAX_EVENT_COUNT} event references")
        for variant in self.variants or []:
            if (
                type(variant.value) is int
                and abs(variant.value) > MAX_VARIANT_INTEGER_MAGNITUDE
            ):
                raise ValueError(
                    f"integer variant values may contain at most {MAX_VARIANT_INTEGER_DIGITS} digits"
                )
            if isinstance(variant.value, float) and not math.isfinite(variant.value):
                raise ValueError("floating-point variant values must be finite")
            allocation = variant.allocation
            if allocation is not None:
                if not allocation.is_finite():
                    raise ValueError("variant allocation must be finite")
                parts = allocation.as_tuple()
                integer_digits = len(parts.digits) + parts.exponent
                if (
                    len(parts.digits) > MAX_ALLOCATION_DIGITS
                    or parts.exponent < -MAX_ALLOCATION_DECIMAL_PLACES
                    or parts.exponent > MAX_ALLOCATION_DIGITS
                    or integer_digits > MAX_ALLOCATION_DIGITS
                ):
                    raise ValueError("variant allocation exceeds the permitted precision")
        return self


class ResolvedProject(DomainModel):
    id: str
    name: str


class ResolvedEnvironment(DomainModel):
    id: str
    name: str
    project_id: str | None = None


class ResolvedVariantOption(DomainModel):
    id: str
    key: str | None
    value_type: Literal["integer", "string", "boolean"]
    value: JsonScalar
    default_allocation: Decimal | None = None


class ResolvedFeature(DomainModel):
    id: str
    name: str
    feature_type: str | None = None
    initial_value: JsonScalar | None = None
    multivariate_options: list[ResolvedVariantOption] | None = None


class ExternalPrerequisite(DomainModel):
    name: str
    status: ReadinessStatus
    source: str
    message: str
    evidence: str | None = None
    independently_verified: bool = True


class PrerequisiteSnapshot(DomainModel):
    """Normalized read-only inspection result consumed by the pure validator."""

    project_status: ReadinessStatus = ReadinessStatus.UNKNOWN
    project_message: str = "Project has not been inspected."
    project: ResolvedProject | None = None
    environment_status: ReadinessStatus = ReadinessStatus.UNKNOWN
    environment_message: str = "Environment has not been inspected."
    environment: ResolvedEnvironment | None = None
    feature_status: ReadinessStatus = ReadinessStatus.UNKNOWN
    feature_message: str = "Feature has not been inspected."
    feature: ResolvedFeature | None = None
    feature_experiment_status: ReadinessStatus = ReadinessStatus.UNKNOWN
    feature_experiment_message: str = "Experiment support has not been established."
    warehouse_status: ReadinessStatus = ReadinessStatus.UNKNOWN
    warehouse_message: str = "Warehouse readiness has not been established."
    warehouse_evidence: str | None = None


class ValidationCheck(DomainModel):
    rule_id: str
    status: CheckStatus
    message: str
    field: str | None = None
    evidence: str | None = None


class ValidationMessage(DomainModel):
    code: str
    message: str
    field: str | None = None


class ValidationReport(DomainModel):
    overall_status: PlanReadiness
    summary: str
    specification: ExperimentSpecification
    resolved_project: ResolvedProject | None = None
    resolved_environment: ResolvedEnvironment | None = None
    resolved_feature: ResolvedFeature | None = None
    variant_allocation: list[VariantSpecification] = Field(default_factory=list)
    primary_metric: MetricSpecification | None = None
    checks: list[ValidationCheck] = Field(default_factory=list)
    errors: list[ValidationMessage] = Field(default_factory=list)
    warnings: list[ValidationMessage] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    external_prerequisites: list[ExternalPrerequisite] = Field(default_factory=list)
    recommended_next_steps: list[str] = Field(default_factory=list)


class ProposedStep(DomainModel):
    step_id: str
    kind: Literal["variant", "metric", "experiment"]
    summary: str
    state: Literal["proposed_not_executed"] = "proposed_not_executed"
    requires_future_approval: Literal[True] = True


class ExperimentPlan(DomainModel):
    summary: str
    specification: ExperimentSpecification
    resolved_project: ResolvedProject | None = None
    resolved_environment: ResolvedEnvironment | None = None
    resolved_feature: ResolvedFeature | None = None
    proposed_steps: list[ProposedStep] = Field(default_factory=list)


class ExperimentPlanResponse(DomainModel):
    plan: ExperimentPlan
    validation: ValidationReport
    execution_enabled: Literal[False] = False


class ExperimentEngineHealth(DomainModel):
    status: Literal["ok"] = "ok"
    engine: Literal["deterministic"] = "deterministic"
    write_operations_enabled: Literal[False] = False
