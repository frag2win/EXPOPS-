"""AI draft envelope kept separate from the authoritative experiment schema."""

from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import Field, StrictStr, field_validator, model_validator

from app.domain.experiments.ambiguity_registry import CANONICAL_AMBIGUITY_PATHS
from app.domain.experiments.models import (
    MAX_ALLOCATION_DECIMAL_PLACES,
    MAX_ALLOCATION_DIGITS,
    MAX_DESCRIPTION_LENGTH,
    MAX_EVENT_COUNT,
    MAX_EVENT_NAME_LENGTH,
    MAX_EXPERIMENT_NAME_LENGTH,
    MAX_HYPOTHESIS_LENGTH,
    MAX_IDENTIFIER_LENGTH,
    MAX_INSTRUMENTATION_EVIDENCE_LENGTH,
    MAX_METRIC_COUNT,
    MAX_METRIC_NAME_LENGTH,
    MAX_NESTED_TEXT_LENGTH,
    MAX_VARIANT_INTEGER_DIGITS,
    MAX_VARIANT_INTEGER_MAGNITUDE,
    MAX_VARIANT_COUNT,
    BoundedJsonScalar,
    BoundedExperimentSpecification,
    DomainModel,
    ExperimentPlanResponse,
    ExperimentSpecification,
    JsonScalar,
    ReadinessValue,
    VariantRole,
)

CanonicalAmbiguityPath = Literal.__getitem__(CANONICAL_AMBIGUITY_PATHS)
MAX_DRAFT_CONSTRAINT_COUNT = 20
MAX_DRAFT_CONSTRAINT_LENGTH = 500
MAX_GENERATED_AMBIGUITY_COUNT = 50


class ProvenanceSource(StrEnum):
    USER_PROVIDED = "USER_PROVIDED"
    AI_INFERRED = "AI_INFERRED"
    USER_CONFIRMED = "USER_CONFIRMED"
    UNKNOWN = "UNKNOWN"


class GeneratedMetric(DomainModel):
    name: StrictStr | None = Field(default=None, max_length=MAX_METRIC_NAME_LENGTH)
    event_name: StrictStr | None = Field(default=None, max_length=MAX_EVENT_NAME_LENGTH)
    aggregation: StrictStr | None = Field(default=None, max_length=64)
    direction: StrictStr | None = Field(default=None, max_length=32)


class GeneratedVariant(DomainModel):
    key: StrictStr | None = Field(default=None, max_length=MAX_IDENTIFIER_LENGTH)
    role: VariantRole | None = None
    value: BoundedJsonScalar | None = None
    allocation: Decimal | None = Field(
        default=None,
        max_digits=MAX_ALLOCATION_DIGITS,
        decimal_places=MAX_ALLOCATION_DECIMAL_PLACES,
    )

    @field_validator("allocation", mode="before")
    @classmethod
    def allocation_must_be_json_number(cls, value: object) -> object:
        if value is None or type(value) is int or isinstance(value, Decimal):
            return value
        raise ValueError("allocation must be a JSON number or null")

    @field_validator("value", mode="before")
    @classmethod
    def integer_value_must_fit_magnitude_bound(cls, value: object) -> object:
        if type(value) is int and abs(value) > MAX_VARIANT_INTEGER_MAGNITUDE:
            raise ValueError(
                f"integer variant values may contain at most {MAX_VARIANT_INTEGER_DIGITS} digits"
            )
        return value


class GeneratedInstrumentation(DomainModel):
    sdk_readiness: Literal["unknown"] = "unknown"
    sdk_evidence: Literal[None] = None
    exposure_identity_strategy: Literal[None] = None
    conversion_identity_strategy: Literal[None] = None
    exposure_event_requirement: Literal[None] = None
    conversion_event_name: Literal[None] = None


class GeneratedSpecification(DomainModel):
    name: StrictStr | None = Field(default=None, max_length=MAX_EXPERIMENT_NAME_LENGTH)
    description: StrictStr | None = Field(default=None, max_length=MAX_DESCRIPTION_LENGTH)
    hypothesis: StrictStr | None = Field(default=None, max_length=MAX_HYPOTHESIS_LENGTH)
    project: StrictStr | None = Field(default=None, max_length=MAX_IDENTIFIER_LENGTH)
    environment: StrictStr | None = Field(default=None, max_length=MAX_IDENTIFIER_LENGTH)
    feature_key: StrictStr | None = Field(default=None, max_length=MAX_IDENTIFIER_LENGTH)
    feature_id: StrictStr | None = Field(default=None, max_length=MAX_IDENTIFIER_LENGTH)
    variants: list[GeneratedVariant] | None = Field(
        default=None, max_length=MAX_VARIANT_COUNT
    )
    primary_metric: GeneratedMetric | None = None
    secondary_metrics: list[GeneratedMetric] = Field(
        default_factory=list, max_length=MAX_METRIC_COUNT
    )
    instrumentation: GeneratedInstrumentation | None = None

    @model_validator(mode="after")
    def total_metric_count_must_be_bounded(self):
        metric_count = len(self.secondary_metrics) + int(self.primary_metric is not None)
        if metric_count > MAX_METRIC_COUNT:
            raise ValueError(f"an experiment may contain at most {MAX_METRIC_COUNT} metrics")
        return self


class GeneratedAmbiguity(DomainModel):
    field_path: CanonicalAmbiguityPath = Field(...)
    reason: StrictStr = Field(..., max_length=MAX_NESTED_TEXT_LENGTH)


class GeneratedDraftContent(DomainModel):
    specification: GeneratedSpecification = Field(...)
    ambiguities: list[GeneratedAmbiguity] = Field(
        default_factory=list, max_length=MAX_GENERATED_AMBIGUITY_COUNT
    )


class ExperimentDraftRequest(DomainModel):
    request: StrictStr = Field(min_length=1, max_length=8000)
    constraints: list[StrictStr] = Field(
        default_factory=list, max_length=MAX_DRAFT_CONSTRAINT_COUNT
    )
    provided_specification: BoundedExperimentSpecification | None = None
    confirmed_specification: BoundedExperimentSpecification | None = None

    @field_validator("provided_specification", "confirmed_specification", mode="before")
    @classmethod
    def base_specifications_are_revalidated_as_bounded(cls, value: object) -> object:
        if isinstance(value, ExperimentSpecification) and not isinstance(
            value, BoundedExperimentSpecification
        ):
            return value.model_dump(mode="python", exclude_unset=True)
        return value

    @field_validator("request")
    @classmethod
    def request_must_not_be_whitespace(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("request cannot be blank")
        return value

    @field_validator("constraints")
    @classmethod
    def constraints_must_be_bounded(cls, values: list[str]) -> list[str]:
        if any(
            not item.strip() or len(item) > MAX_DRAFT_CONSTRAINT_LENGTH
            for item in values
        ):
            raise ValueError(
                f"each constraint must contain 1 to {MAX_DRAFT_CONSTRAINT_LENGTH} characters"
            )
        return values

    @model_validator(mode="after")
    def combined_specifications_must_be_bounded(self):
        specifications = (
            self.provided_specification,
            self.confirmed_specification,
        )
        variant_count = sum(
            len(specification.variants or [])
            for specification in specifications
            if specification is not None
        )
        metric_count = sum(
            len(specification.secondary_metrics)
            + int(specification.primary_metric is not None)
            for specification in specifications
            if specification is not None
        )
        event_count = sum(
            sum(
                metric.event_name is not None
                for metric in (
                    ([specification.primary_metric]
                     if specification.primary_metric is not None
                     else [])
                    + specification.secondary_metrics
                )
            )
            + int(specification.instrumentation.exposure_event_requirement is not None)
            + int(specification.instrumentation.conversion_event_name is not None)
            for specification in specifications
            if specification is not None
        )
        if variant_count > MAX_VARIANT_COUNT:
            raise ValueError(
                f"provided and confirmed specifications may contain at most {MAX_VARIANT_COUNT} variants combined"
            )
        if metric_count > MAX_METRIC_COUNT:
            raise ValueError(
                f"provided and confirmed specifications may contain at most {MAX_METRIC_COUNT} metrics combined"
            )
        if event_count > MAX_EVENT_COUNT:
            raise ValueError(
                f"provided and confirmed specifications may contain at most {MAX_EVENT_COUNT} event references combined"
            )
        return self


class FieldProvenance(DomainModel):
    field_path: str
    source: ProvenanceSource
    explanation: str


class SuggestedValue(DomainModel):
    field_path: str
    value: JsonScalar | Decimal | None
    requires_confirmation: Literal[True] = True


class DraftConflict(DomainModel):
    field_path: str
    message: str
    clarification_question: str


class DetectedAmbiguity(DomainModel):
    field_path: str
    message: str


class GenerationMetadata(DomainModel):
    provider: str
    model: str
    duration_ms: int = Field(ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)


class ExperimentDraftResponse(DomainModel):
    specification: ExperimentSpecification
    provenance: list[FieldProvenance]
    missing_information: list[str]
    clarification_questions: list[str]
    suggested_values: list[SuggestedValue]
    conflicts: list[DraftConflict]
    ambiguities: list[DetectedAmbiguity]
    planning: ExperimentPlanResponse
    generation: GenerationMetadata
    execution_performed: Literal[False] = False
