"""Controlled Flagsmith write adapter with mandatory read-after-write verification."""

from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import Field, StrictBool, StrictInt, StrictStr, model_validator

from app.integrations.flagsmith.adapter import FlagsmithAdapter
from app.integrations.flagsmith.exceptions import (
    FlagsmithAuthenticationError,
    FlagsmithConfigurationError,
    FlagsmithError,
    FlagsmithPermissionError,
    FlagsmithUnsupportedOperationError,
)
from app.integrations.flagsmith.schemas import ApiModel, FeatureVariantOption
from app.integrations.flagsmith.write_client import (
    FlagsmithWriteClient,
    MultivariateOptionWritePayload,
)


class WriteVerificationOutcome(StrEnum):
    VERIFIED = "VERIFIED"
    MISMATCH = "MISMATCH"
    UNCERTAIN = "UNCERTAIN"


class MultivariateOptionWriteRequest(ApiModel):
    operation: Literal["create_multivariate_option", "update_multivariate_option"]
    project_id: StrictStr = Field(min_length=1, max_length=128)
    feature_id: StrictStr = Field(min_length=1, max_length=128)
    option_id: StrictStr | None = Field(default=None, min_length=1, max_length=128)
    key: StrictStr | None = Field(default=None, min_length=1, max_length=128)
    value_type: Literal["integer", "string", "boolean"]
    value: StrictBool | StrictInt | StrictStr
    default_allocation: Decimal = Field(ge=0, le=100)

    @model_validator(mode="after")
    def validate_operation_fields(self) -> "MultivariateOptionWriteRequest":
        if self.operation == "create_multivariate_option" and self.option_id is not None:
            raise ValueError("option_id must not be set when creating a multivariate option.")
        if self.operation == "update_multivariate_option" and self.option_id is None:
            raise ValueError("option_id is required when updating a multivariate option.")
        return self


class WriteVerificationResult(ApiModel):
    operation: Literal["create_multivariate_option", "update_multivariate_option"]
    outcome: WriteVerificationOutcome
    verified: bool
    option_id: str | None = None
    expected: FeatureVariantOption
    observed: FeatureVariantOption | None = None
    message: str


def _option_matches(expected: FeatureVariantOption, observed: FeatureVariantOption) -> bool:
    if observed.value_type != expected.value_type:
        return False
    if type(observed.value) is not type(expected.value) or observed.value != expected.value:
        return False
    if observed.default_allocation != expected.default_allocation:
        return False
    if expected.key is not None and observed.key != expected.key:
        return False
    return True


class FlagsmithWriteAdapter:
    """Allowlisted write adapter that verifies every mutation with a separate GET."""

    def __init__(self, client: FlagsmithWriteClient) -> None:
        self.client = client

    @property
    def configured(self) -> bool:
        return self.client.configured

    async def apply_multivariate_option(
        self,
        request: MultivariateOptionWriteRequest,
    ) -> WriteVerificationResult:
        if not self.client.configured:
            raise FlagsmithConfigurationError("Flagsmith write credentials are not configured")

        payload = MultivariateOptionWritePayload(
            value_type=request.value_type,
            value=request.value,
            default_percentage_allocation=request.default_allocation,
            key=request.key,
        )
        expected = FeatureVariantOption(
            id=request.option_id or "pending",
            key=request.key,
            value_type=request.value_type,
            value=request.value,
            default_allocation=request.default_allocation,
        )

        try:
            if request.operation == "create_multivariate_option":
                write_response = await self.client.create_multivariate_option(
                    request.project_id,
                    request.feature_id,
                    payload,
                )
                raw_id = write_response.get("id")
                if raw_id is None:
                    return WriteVerificationResult(
                        operation=request.operation,
                        outcome=WriteVerificationOutcome.UNCERTAIN,
                        verified=False,
                        expected=expected,
                        message="Flagsmith write response did not include the created option ID.",
                    )
                target_option_id = str(raw_id)
            elif request.operation == "update_multivariate_option":
                assert request.option_id is not None
                await self.client.update_multivariate_option(
                    request.project_id,
                    request.feature_id,
                    request.option_id,
                    payload,
                )
                target_option_id = request.option_id
            else:
                raise FlagsmithUnsupportedOperationError(
                    "Requested Flagsmith write operation is not allowlisted"
                )
        except (
            FlagsmithConfigurationError,
            FlagsmithAuthenticationError,
            FlagsmithPermissionError,
            FlagsmithUnsupportedOperationError,
        ):
            raise
        except FlagsmithError as error:
            return WriteVerificationResult(
                operation=request.operation,
                outcome=WriteVerificationOutcome.UNCERTAIN,
                verified=False,
                option_id=request.option_id,
                expected=expected,
                message=f"Write outcome is uncertain: {error}",
            )

        expected = expected.model_copy(update={"id": target_option_id})
        try:
            raw_feature = await self.client.read_feature(
                request.project_id,
                request.feature_id,
            )
            feature = FlagsmithAdapter._feature(raw_feature)
        except FlagsmithError as error:
            return WriteVerificationResult(
                operation=request.operation,
                outcome=WriteVerificationOutcome.UNCERTAIN,
                verified=False,
                option_id=target_option_id,
                expected=expected,
                message=f"Read-after-write verification failed: {error}",
            )

        observed = next(
            (opt for opt in (feature.multivariate_options or []) if opt.id == target_option_id),
            None,
        )
        if observed is None or not _option_matches(expected, observed):
            return WriteVerificationResult(
                operation=request.operation,
                outcome=WriteVerificationOutcome.MISMATCH,
                verified=False,
                option_id=target_option_id,
                expected=expected,
                observed=observed,
                message="Read-after-write verification did not match the intended option state.",
            )

        return WriteVerificationResult(
            operation=request.operation,
            outcome=WriteVerificationOutcome.VERIFIED,
            verified=True,
            option_id=target_option_id,
            expected=expected,
            observed=observed,
            message="Write verified by subsequent GET read.",
        )
