"""Isolated, allowlisted Flagsmith Management API write client."""

import ipaddress
import json
import re
from decimal import Decimal
from typing import Literal
from urllib.parse import quote, unquote, urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StrictStr, model_validator

from app.integrations.flagsmith.client import _origin_key
from app.integrations.flagsmith.exceptions import (
    FlagsmithAuthenticationError,
    FlagsmithConfigurationError,
    FlagsmithInvalidResponseError,
    FlagsmithNotFoundError,
    FlagsmithPermissionError,
    FlagsmithRateLimitError,
    FlagsmithUnavailableError,
    FlagsmithUnsupportedOperationError,
)

MAX_WRITE_RESPONSE_BYTES = 1 * 1024 * 1024
WRITE_STREAM_CHUNK_BYTES = 64 * 1024
_MALFORMED_PERCENT_ESCAPE = re.compile(r"%(?![0-9a-fA-F]{2})")
_ENCODED_SEPARATOR = re.compile(r"%(?:2f|5c)", re.IGNORECASE)

ALLOWED_WRITE_OPERATIONS = frozenset({
    "create_multivariate_option",
    "update_multivariate_option",
})


_VALUE_TYPE_TO_API: dict[str, tuple[str, str]] = {
    "string": ("unicode", "string_value"),
    "integer": ("int", "integer_value"),
    "boolean": ("bool", "boolean_value"),
}
_VALID_OPTION_KEY = re.compile(r"^[-a-zA-Z0-9_]+$")


class MultivariateOptionWritePayload(BaseModel):
    """Strict Flagsmith /mv-options/ request payload."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    value_type: Literal["integer", "string", "boolean"]
    value: StrictBool | StrictInt | StrictStr
    default_percentage_allocation: Decimal = Field(ge=0, le=100)
    key: StrictStr | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        pattern=_VALID_OPTION_KEY,
    )

    @model_validator(mode="after")
    def validate_value_matches_type(self) -> "MultivariateOptionWritePayload":
        if self.value_type == "boolean" and type(self.value) is not bool:
            raise ValueError("Boolean option requires a boolean value.")
        if self.value_type == "integer" and type(self.value) is not int:
            raise ValueError("Integer option requires an integer value.")
        if self.value_type == "string" and type(self.value) is not str:
            raise ValueError("String option requires a string value.")
        return self

    def to_api_dict(self, *, feature_id: str) -> dict[str, object]:
        if not isinstance(feature_id, str) or not feature_id.isascii() or not feature_id.isdigit():
            raise ValueError("feature_id must be a positive integer.")
        numeric_feature_id = int(feature_id)
        if numeric_feature_id <= 0:
            raise ValueError("feature_id must be a positive integer.")
        api_type, value_field = _VALUE_TYPE_TO_API[self.value_type]
        payload: dict[str, object] = {
            "feature": numeric_feature_id,
            "type": api_type,
            value_field: self.value,
            "default_percentage_allocation": float(self.default_percentage_allocation),
        }
        if self.key is not None:
            payload["key"] = self.key
        return payload


def _validate_write_base_url(base_url: str) -> str:
    candidate = base_url.strip().rstrip("/")
    if not candidate or any(ord(char) <= 32 or ord(char) == 127 for char in candidate):
        raise FlagsmithConfigurationError("Flagsmith write API URL is invalid")
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        raise FlagsmithConfigurationError("Flagsmith write API URL is invalid") from None
    origin = _origin_key(parsed)
    if origin is None or parsed.query or parsed.fragment or "?" in candidate or "#" in candidate:
        raise FlagsmithConfigurationError("Flagsmith write API URL is invalid")
    scheme, host, _ = origin
    if scheme == "http":
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = host == "localhost"
        if not loopback:
            raise FlagsmithConfigurationError(
                "Flagsmith write API URL must use HTTPS outside loopback development"
            )
    return candidate


def _safe_segment(value: str, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    stripped = value.strip()
    if (
        not stripped
        or stripped != value
        or len(stripped) > 128
        or "/" in stripped
        or "\\" in stripped
        or stripped in {".", ".."}
        or _MALFORMED_PERCENT_ESCAPE.search(stripped)
        or _ENCODED_SEPARATOR.search(stripped)
        or any(ord(char) <= 32 or ord(char) == 127 for char in stripped)
    ):
        raise ValueError(f"{label} is invalid")
    decoded = unquote(stripped, encoding="utf-8", errors="strict")
    if "/" in decoded or "\\" in decoded or decoded in {".", ".."}:
        raise ValueError(f"{label} is invalid")
    return quote(stripped, safe="")


class FlagsmithWriteClient:
    """Isolated, allowlisted HTTP client using FLAGSMITH_WRITE_API_KEY only."""

    def __init__(
        self,
        base_url: str,
        write_api_key: str | None,
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = _validate_write_base_url(base_url)
        self._write_api_key = write_api_key.strip() if write_api_key else ""
        self.timeout = timeout
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._write_api_key)

    def _client(self) -> httpx.AsyncClient:
        if not self.configured:
            raise FlagsmithConfigurationError("Flagsmith write credentials are not configured")
        return httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "Authorization": f"Api-Key {self._write_api_key}",
                "Accept": "application/json",
                "Accept-Encoding": "identity",
            },
            timeout=httpx.Timeout(self.timeout),
            follow_redirects=False,
            transport=self._transport,
        )

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        status = response.status_code
        if 300 <= status < 400:
            raise FlagsmithInvalidResponseError("Flagsmith write rejected an unexpected redirect")
        if status == 401:
            raise FlagsmithAuthenticationError("Flagsmith rejected the configured write credential")
        if status == 403:
            raise FlagsmithPermissionError("Flagsmith denied write access to the requested resource")
        if status == 404:
            raise FlagsmithNotFoundError("The requested Flagsmith resource was not found")
        if status == 429:
            raise FlagsmithRateLimitError("Flagsmith rate limit was reached")
        if status >= 500:
            raise FlagsmithUnavailableError("Flagsmith is temporarily unavailable")
        if status >= 400:
            raise FlagsmithInvalidResponseError(
                f"Flagsmith rejected the write request (HTTP {status})"
            )

    async def _execute_allowlisted(
        self,
        operation: str,
        method: Literal["GET", "POST", "PATCH"],
        path: str,
        *,
        json_body: dict[str, object] | None = None,
    ) -> dict[str, object]:
        if operation not in ALLOWED_WRITE_OPERATIONS and operation != "read_feature_verification":
            raise FlagsmithUnsupportedOperationError(
                "Requested Flagsmith write operation is not allowlisted"
            )
        if path.startswith(("http://", "https://")) or ".." in path.split("/"):
            raise FlagsmithInvalidResponseError("Only fixed relative Flagsmith API paths are allowed")
        try:
            async with self._client() as client:
                body = bytearray()
                chunk_size = min(WRITE_STREAM_CHUNK_BYTES, MAX_WRITE_RESPONSE_BYTES + 1)
                async with client.stream(method, path, json=json_body) as response:
                    self._raise_for_status(response)
                    encoding = response.headers.get("content-encoding", "identity").strip().casefold()
                    if encoding not in {"", "identity"}:
                        raise FlagsmithInvalidResponseError(
                            "Flagsmith returned an unsupported content encoding"
                        )
                    async for chunk in response.aiter_bytes(chunk_size=chunk_size):
                        if len(body) + len(chunk) > MAX_WRITE_RESPONSE_BYTES:
                            raise FlagsmithInvalidResponseError(
                                "Flagsmith response exceeded the byte limit"
                            )
                        body.extend(chunk)
        except (
            FlagsmithAuthenticationError,
            FlagsmithConfigurationError,
            FlagsmithInvalidResponseError,
            FlagsmithNotFoundError,
            FlagsmithPermissionError,
            FlagsmithRateLimitError,
            FlagsmithUnavailableError,
            FlagsmithUnsupportedOperationError,
        ):
            raise
        except httpx.TimeoutException:
            raise FlagsmithUnavailableError("Flagsmith request timed out") from None
        except httpx.RequestError:
            raise FlagsmithUnavailableError("Could not connect to Flagsmith") from None

        try:
            parsed = json.loads(bytes(body))
        except ValueError:
            raise FlagsmithInvalidResponseError("Flagsmith returned invalid JSON") from None
        if not isinstance(parsed, dict):
            raise FlagsmithInvalidResponseError("Flagsmith returned an unexpected JSON shape")
        return parsed

    async def create_multivariate_option(
        self,
        project_id: str,
        feature_id: str,
        payload: MultivariateOptionWritePayload,
    ) -> dict[str, object]:
        project = _safe_segment(project_id, "project_id")
        feature = _safe_segment(feature_id, "feature_id")
        body = payload.to_api_dict(feature_id=feature_id)
        return await self._execute_allowlisted(
            "create_multivariate_option",
            "POST",
            f"/api/v1/projects/{project}/features/{feature}/mv-options/",
            json_body=body,
        )

    async def update_multivariate_option(
        self,
        project_id: str,
        feature_id: str,
        option_id: str,
        payload: MultivariateOptionWritePayload,
    ) -> dict[str, object]:
        project = _safe_segment(project_id, "project_id")
        feature = _safe_segment(feature_id, "feature_id")
        option = _safe_segment(option_id, "option_id")
        body = payload.to_api_dict(feature_id=feature_id)
        return await self._execute_allowlisted(
            "update_multivariate_option",
            "PATCH",
            f"/api/v1/projects/{project}/features/{feature}/mv-options/{option}/",
            json_body=body,
        )

    async def read_feature(
        self,
        project_id: str,
        feature_id: str,
    ) -> dict[str, object]:
        project = _safe_segment(project_id, "project_id")
        feature = _safe_segment(feature_id, "feature_id")
        return await self._execute_allowlisted(
            "read_feature_verification",
            "GET",
            f"/api/v1/projects/{project}/features/{feature}/",
        )
