import json
from decimal import Decimal

import httpx
import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.integrations.flagsmith.client import FlagsmithClient
from app.integrations.flagsmith.exceptions import (
    FlagsmithAuthenticationError,
    FlagsmithConfigurationError,
    FlagsmithInvalidResponseError,
    FlagsmithPermissionError,
    FlagsmithUnsupportedOperationError,
)
from app.integrations.flagsmith.write_adapter import (
    FlagsmithWriteAdapter,
    MultivariateOptionWriteRequest,
    WriteVerificationOutcome,
)
from app.integrations.flagsmith.write_client import (
    FlagsmithWriteClient,
    MAX_WRITE_RESPONSE_BYTES,
    MultivariateOptionWritePayload,
)

WRITE_SECRET = "fs-write-secret-do-not-leak"
READ_SECRET = "fs-read-only-secret-do-not-leak"


def test_read_and_write_credentials_are_strictly_isolated():
    settings = Settings(
        _env_file=None,
        flagsmith_api_key=READ_SECRET,
        flagsmith_write_api_key=None,
    )
    assert settings.flagsmith_api_key is not None
    assert settings.flagsmith_write_api_key is None

    write_client = FlagsmithWriteClient(
        settings.flagsmith_api_url,
        settings.flagsmith_write_api_key.get_secret_value()
        if settings.flagsmith_write_api_key
        else None,
    )
    assert write_client.configured is False
    assert FlagsmithClient(settings.flagsmith_api_url, READ_SECRET).configured is True


async def test_missing_write_credential_fails_closed():
    adapter = FlagsmithWriteAdapter(FlagsmithWriteClient("https://api.flagsmith.com", None))
    req = MultivariateOptionWriteRequest(
        operation="create_multivariate_option",
        project_id="1",
        feature_id="10",
        value_type="boolean",
        value=True,
        default_allocation=Decimal("50"),
    )
    with pytest.raises(FlagsmithConfigurationError, match="write credentials"):
        await adapter.apply_multivariate_option(req)


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://api.flagsmith.com",
        "https://user:pass@api.flagsmith.com",
        "https://api.flagsmith.com?x=1",
        "https://api.flagsmith.com#frag",
        "ftp://api.flagsmith.com",
    ],
)
def test_write_client_rejects_invalid_or_insecure_origin(bad_url):
    with pytest.raises(FlagsmithConfigurationError):
        FlagsmithWriteClient(bad_url, WRITE_SECRET)


async def test_write_client_rejects_redirects_and_cross_origin_location():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            302,
            headers={"Location": "https://evil.example.invalid/steal-key"},
        )

    client = FlagsmithWriteClient(
        "https://api.flagsmith.com",
        WRITE_SECRET,
        transport=httpx.MockTransport(handler),
    )
    async with client._client() as http_client:
        assert http_client.follow_redirects is False

    payload = MultivariateOptionWritePayload(
        value_type="boolean", value=True, default_percentage_allocation=Decimal("50"),
    )
    with pytest.raises(FlagsmithInvalidResponseError, match="redirect"):
        await client.create_multivariate_option("1", "10", payload)
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("status_code", "exc_type"),
    [
        (401, FlagsmithAuthenticationError),
        (403, FlagsmithPermissionError),
    ],
)
async def test_write_client_maps_auth_errors_without_leaking_secret(status_code, exc_type):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Api-Key {WRITE_SECRET}"
        return httpx.Response(status_code, text=f"bad key {WRITE_SECRET}")

    adapter = FlagsmithWriteAdapter(
        FlagsmithWriteClient(
            "https://api.flagsmith.com",
            WRITE_SECRET,
            transport=httpx.MockTransport(handler),
        )
    )
    req = MultivariateOptionWriteRequest(
        operation="create_multivariate_option",
        project_id="1",
        feature_id="10",
        value_type="boolean",
        value=True,
        default_allocation=Decimal("50"),
    )
    with pytest.raises(exc_type) as err:
        await adapter.apply_multivariate_option(req)
    assert WRITE_SECRET not in str(err.value)


async def test_write_client_rejects_oversized_and_malformed_responses():
    def oversized_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(201, content=b"x" * (MAX_WRITE_RESPONSE_BYTES + 1))

    client_big = FlagsmithWriteClient(
        "https://api.flagsmith.com",
        WRITE_SECRET,
        transport=httpx.MockTransport(oversized_handler),
    )
    payload = MultivariateOptionWritePayload(
        value_type="string", value="v2", default_percentage_allocation=Decimal("50"),
    )
    with pytest.raises(FlagsmithInvalidResponseError, match="byte limit"):
        await client_big.create_multivariate_option("1", "10", payload)

    def bad_json_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(201, content=b"not-json")

    client_bad = FlagsmithWriteClient(
        "https://api.flagsmith.com",
        WRITE_SECRET,
        transport=httpx.MockTransport(bad_json_handler),
    )
    with pytest.raises(FlagsmithInvalidResponseError, match="invalid JSON"):
        await client_bad.create_multivariate_option("1", "10", payload)


async def test_write_client_rejects_unsupported_operation_and_has_no_generic_method():
    client = FlagsmithWriteClient("https://api.flagsmith.com", WRITE_SECRET)
    assert not hasattr(client, "request")
    with pytest.raises(FlagsmithUnsupportedOperationError):
        await client._execute_allowlisted("delete_project", "POST", "/api/v1/projects/1/")


def test_payload_and_request_schema_validation():
    with pytest.raises(ValidationError):
        MultivariateOptionWritePayload(
            value_type="integer",
            value=True,
            default_percentage_allocation=Decimal("50"),
        )
    with pytest.raises(ValidationError):
        MultivariateOptionWriteRequest(
            operation="create_multivariate_option",
            project_id="1",
            feature_id="10",
            option_id="99",
            value_type="boolean",
            value=True,
            default_allocation=Decimal("50"),
        )
    with pytest.raises(ValidationError):
        MultivariateOptionWriteRequest(
            operation="update_multivariate_option",
            project_id="1",
            feature_id="10",
            value_type="boolean",
            value=True,
            default_allocation=Decimal("50"),
        )


async def test_successful_create_and_update_verified_by_separate_get():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, request.content.decode("utf-8")))
        if request.method == "POST" and request.url.path == "/api/v1/projects/1/features/10/mv-options/":
            return httpx.Response(201, json={"id": 42, "boolean_value": True, "default_percentage_allocation": 30.0})
        if request.method == "PATCH" and request.url.path == "/api/v1/projects/1/features/10/mv-options/42/":
            return httpx.Response(200, json={"id": 42, "boolean_value": False, "default_percentage_allocation": 70.0})
        if request.method == "GET" and request.url.path == "/api/v1/projects/1/features/10/":
            is_after_patch = any(m == "PATCH" for m, _, _ in seen)
            return httpx.Response(
                200,
                json={
                    "id": 10,
                    "name": "checkout_simplified",
                    "type": "MULTIVARIATE",
                    "multivariate_options": [
                        {
                            "id": 42,
                            "key": "simplified",
                            "type": "bool",
                            "boolean_value": not is_after_patch,
                            "default_percentage_allocation": 70.0 if is_after_patch else 30.0,
                        }
                    ],
                },
            )
        raise AssertionError(f"Unexpected call: {request.method} {request.url}")

    adapter = FlagsmithWriteAdapter(
        FlagsmithWriteClient(
            "https://api.flagsmith.com",
            WRITE_SECRET,
            transport=httpx.MockTransport(handler),
        )
    )
    created = await adapter.apply_multivariate_option(
        MultivariateOptionWriteRequest(
            operation="create_multivariate_option",
            project_id="1",
            feature_id="10",
            key="simplified",
            value_type="boolean",
            value=True,
            default_allocation=Decimal("30"),
        )
    )
    assert created.outcome == WriteVerificationOutcome.VERIFIED
    assert created.verified is True
    assert created.option_id == "42"

    updated = await adapter.apply_multivariate_option(
        MultivariateOptionWriteRequest(
            operation="update_multivariate_option",
            project_id="1",
            feature_id="10",
            option_id="42",
            key="simplified",
            value_type="boolean",
            value=False,
            default_allocation=Decimal("70"),
        )
    )
    assert updated.outcome == WriteVerificationOutcome.VERIFIED
    assert updated.verified is True
    assert [(m, p) for m, p, _ in seen] == [
        ("POST", "/api/v1/projects/1/features/10/mv-options/"),
        ("GET", "/api/v1/projects/1/features/10/"),
        ("PATCH", "/api/v1/projects/1/features/10/mv-options/42/"),
        ("GET", "/api/v1/projects/1/features/10/"),
    ]


async def test_write_followed_by_mismatched_get_returns_mismatch():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(201, json={"id": 42})
        return httpx.Response(
            200,
            json={
                "id": 10,
                "name": "checkout_simplified",
                "type": "MULTIVARIATE",
                "multivariate_options": [
                    {
                        "id": 42,
                        "key": "simplified",
                        "type": "bool",
                        "boolean_value": False,
                        "default_percentage_allocation": 10.0,
                    }
                ],
            },
        )

    adapter = FlagsmithWriteAdapter(
        FlagsmithWriteClient(
            "https://api.flagsmith.com",
            WRITE_SECRET,
            transport=httpx.MockTransport(handler),
        )
    )
    result = await adapter.apply_multivariate_option(
        MultivariateOptionWriteRequest(
            operation="create_multivariate_option",
            project_id="1",
            feature_id="10",
            key="simplified",
            value_type="boolean",
            value=True,
            default_allocation=Decimal("30"),
        )
    )
    assert result.outcome == WriteVerificationOutcome.MISMATCH
    assert result.verified is False
    assert WRITE_SECRET not in json.dumps(result.model_dump(mode="json"))


async def test_timeout_marks_outcome_uncertain_without_retrying():
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("timed out after request sent")

    adapter = FlagsmithWriteAdapter(
        FlagsmithWriteClient(
            "https://api.flagsmith.com",
            WRITE_SECRET,
            transport=httpx.MockTransport(handler),
        )
    )
    result = await adapter.apply_multivariate_option(
        MultivariateOptionWriteRequest(
            operation="create_multivariate_option",
            project_id="1",
            feature_id="10",
            value_type="boolean",
            value=True,
            default_allocation=Decimal("50"),
        )
    )
    assert attempts == 1
    assert result.outcome == WriteVerificationOutcome.UNCERTAIN
    assert result.verified is False


def test_readonly_client_also_pins_follow_redirects_false():
    client = FlagsmithClient("https://api.flagsmith.com", READ_SECRET)
    assert client._client().follow_redirects is False


def test_dependency_factory_wires_management_token_without_exposing_secret():
    from app.api.dependencies import build_flagsmith_write_adapter
    from app.main import create_app

    settings = Settings(
        _env_file=None,
        flagsmith_api_key=READ_SECRET,
        flagsmith_write_api_key=None,
    )
    adapter = build_flagsmith_write_adapter(settings)
    assert adapter.configured is True
    assert adapter.client._write_api_key == READ_SECRET
    assert READ_SECRET not in repr(settings)

    app = create_app(settings)
    assert app.state.flagsmith_write_adapter.configured is True
    assert app.state.flagsmith_write_adapter.client._write_api_key == READ_SECRET

    unconfigured = build_flagsmith_write_adapter(Settings(_env_file=None))
    assert unconfigured.configured is False


@pytest.mark.parametrize(
    ("value_type", "value", "expected_api_type", "expected_field"),
    [
        ("string", "probe_value", "unicode", "string_value"),
        ("integer", 42, "int", "integer_value"),
        ("boolean", True, "bool", "boolean_value"),
    ],
)
def test_payload_serializer_emits_exact_flagsmith_schema(
    value_type, value, expected_api_type, expected_field,
):
    payload = MultivariateOptionWritePayload(
        value_type=value_type,
        value=value,
        default_percentage_allocation=Decimal("25.5"),
        key="expops_probe-v1",
    )
    serialized = payload.to_api_dict(feature_id="309480")
    assert serialized == {
        "feature": 309480,
        "type": expected_api_type,
        expected_field: value,
        "default_percentage_allocation": 25.5,
        "key": "expops_probe-v1",
    }
    for unused in ("string_value", "integer_value", "boolean_value"):
        if unused != expected_field:
            assert unused not in serialized


@pytest.mark.parametrize("bad_feature_id", ["0", "-1", "abc", "12.3", " 10 ", ""])
async def test_invalid_feature_id_rejected_before_http_call(bad_feature_id):
    called = False

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(201, json={"id": 1})

    client = FlagsmithWriteClient(
        "https://api.flagsmith.com",
        WRITE_SECRET,
        transport=httpx.MockTransport(handler),
    )
    payload = MultivariateOptionWritePayload(
        value_type="string",
        value="probe_value",
        default_percentage_allocation=Decimal("0"),
        key="expops_probe_v1",
    )
    with pytest.raises(ValueError):
        await client.create_multivariate_option("56110", bad_feature_id, payload)
    with pytest.raises(ValueError):
        await client.update_multivariate_option("56110", bad_feature_id, "39858", payload)
    assert called is False


@pytest.mark.parametrize("bad_key", ["", "has space", "bad/slash", "bad.dot", "a!b"])
def test_invalid_option_key_pattern_rejected(bad_key):
    with pytest.raises(ValidationError):
        MultivariateOptionWritePayload(
            value_type="string",
            value="probe_value",
            default_percentage_allocation=Decimal("0"),
            key=bad_key,
        )


async def test_create_and_update_both_send_integer_feature_and_type_in_body():
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append((request.method, json.loads(request.content.decode("utf-8"))))
        return httpx.Response(200, json={"id": 99})

    client = FlagsmithWriteClient(
        "https://api.flagsmith.com",
        WRITE_SECRET,
        transport=httpx.MockTransport(handler),
    )
    payload = MultivariateOptionWritePayload(
        value_type="string",
        value="probe_value",
        default_percentage_allocation=Decimal("0"),
        key="expops_probe_v1",
    )
    await client.create_multivariate_option("56110", "309480", payload)
    await client.update_multivariate_option("56110", "309480", "99", payload)
    expected_body = {
        "feature": 309480,
        "type": "unicode",
        "string_value": "probe_value",
        "default_percentage_allocation": 0.0,
        "key": "expops_probe_v1",
    }
    assert bodies == [("POST", expected_body), ("PATCH", expected_body)]


async def test_http_400_retains_status_without_retrying_or_leaking_secret():
    attempts = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(400, json={"feature": [f"secret={WRITE_SECRET}"]})

    adapter = FlagsmithWriteAdapter(
        FlagsmithWriteClient(
            "https://api.flagsmith.com",
            WRITE_SECRET,
            transport=httpx.MockTransport(handler),
        )
    )
    result = await adapter.apply_multivariate_option(
        MultivariateOptionWriteRequest(
            operation="create_multivariate_option",
            project_id="56110",
            feature_id="309480",
            key="expops_probe_v1",
            value_type="string",
            value="probe_value",
            default_allocation=Decimal("0"),
        )
    )
    assert attempts == 1
    assert result.outcome == WriteVerificationOutcome.UNCERTAIN
    assert result.verified is False
    assert "HTTP 400" in result.message
    assert WRITE_SECRET not in result.message
