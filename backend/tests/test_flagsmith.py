"""Mocked Flagsmith adapter, API, and security contract tests."""

import asyncio
import gzip
import logging
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.integrations.flagsmith.adapter import FlagsmithAdapter
from app.integrations.flagsmith.client import FlagsmithClient
from app.integrations.flagsmith import client as flagsmith_client_module
from app.integrations.flagsmith.exceptions import (
    FlagsmithAuthenticationError,
    FlagsmithInvalidResponseError,
    FlagsmithNotFoundError,
    FlagsmithPermissionError,
    FlagsmithRateLimitError,
    FlagsmithUnavailableError,
)
from app.main import create_app


def make_adapter(handler, api_key="unit-test-secret"):
    transport = httpx.MockTransport(handler)
    return FlagsmithAdapter(FlagsmithClient("https://api.flagsmith.com", api_key, 0.5, transport))


class _ChunkedResponseStream(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks
        self.yielded_chunks = 0

    async def __aiter__(self):
        for chunk in self.chunks:
            self.yielded_chunks += 1
            yield chunk

    async def aclose(self):
        return None


@pytest.mark.asyncio
async def test_cross_host_redirect_does_not_forward_authorization_header():
    calls = []

    def redirect_to_untrusted_host(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.host, "Authorization" in request.headers))
        return httpx.Response(
            302,
            headers={"Location": "https://attacker.invalid/collect"},
        )

    client = FlagsmithClient(
        "https://api.flagsmith.com",
        "unit-test-secret",
        transport=httpx.MockTransport(redirect_to_untrusted_host),
    )

    with pytest.raises(FlagsmithInvalidResponseError):
        await client.get_json("/api/v1/projects/")

    assert calls == [("api.flagsmith.com", True)]


@pytest.mark.asyncio
async def test_get_all_preserves_normal_same_origin_pagination():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        if request.url.query == b"":
            return httpx.Response(
                200,
                json={
                    "results": [{"id": 1}],
                    "next": "https://API.FLAGSMITH.COM/api/v1/projects/?page=2",
                },
            )
        return httpx.Response(200, json={"results": [{"id": 2}], "next": None})

    client = FlagsmithClient(
        "https://api.flagsmith.com",
        "pagination-test-secret",
        transport=httpx.MockTransport(handler),
    )

    assert await client.get_all("/api/v1/projects/") == [{"id": 1}, {"id": 2}]
    assert len(calls) == 2
    assert calls[1].query == b"page=2"


@pytest.mark.asyncio
async def test_get_all_rejects_cross_origin_links_without_leaking_api_key():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.host)
        return httpx.Response(
            200,
            json={
                "results": [{"id": 1}],
                "next": "https://attacker.invalid/api/v1/projects/?page=2",
            },
        )

    client = FlagsmithClient(
        "https://api.flagsmith.com",
        "pagination-test-secret",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(FlagsmithInvalidResponseError) as error:
        await client.get_all("/api/v1/projects/")

    assert calls == ["api.flagsmith.com"]
    assert "pagination-test-secret" not in str(error.value)
    assert "attacker.invalid" not in str(error.value)


@pytest.mark.parametrize(
    "next_link",
    [
        "/api/v1/../admin",
        "/api/v1/%2e%2e/admin",
        "/api/v1/%252e%252e/admin",
        "/api/v1/%25252e%25252e/admin",
        "/api/v1/%2f..%2fadmin",
        "/api/v1/%5c..%5cadmin",
        "/api/v1/%252f..%255cadmin",
        "/api/v1/%2",
    ],
)
@pytest.mark.asyncio
async def test_get_all_rejects_ambiguous_or_traversal_paths(next_link):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={"results": [], "next": next_link},
        )

    client = FlagsmithClient(
        "https://api.flagsmith.com",
        "pagination-test-secret",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(FlagsmithInvalidResponseError) as error:
        await client.get_all("/api/v1/projects/")

    assert len(requests) == 1
    assert "pagination-test-secret" not in str(error.value)
    assert "admin" not in str(error.value)


@pytest.mark.parametrize(
    "next_links",
    [
        ["/api/v1/projects/?page=2", "/api/v1/projects/?page=2"],
        ["/api/v1/projects/?page=2", "/api/v1/projects/"],
    ],
)
@pytest.mark.asyncio
async def test_get_all_detects_repeated_links_and_pagination_cycles(next_links):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        next_link = next_links[len(calls) - 1]
        return httpx.Response(
            200,
            json={"results": [{"page": len(calls)}], "next": next_link},
        )

    client = FlagsmithClient(
        "https://api.flagsmith.com",
        "pagination-test-secret",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(FlagsmithInvalidResponseError, match="cycle") as error:
        await client.get_all("/api/v1/projects/")

    assert len(calls) == 2
    assert "pagination-test-secret" not in str(error.value)


@pytest.mark.asyncio
async def test_get_all_enforces_maximum_page_count(monkeypatch):
    monkeypatch.setattr(flagsmith_client_module, "MAX_PAGINATION_PAGES", 2)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        return httpx.Response(
            200,
            json={
                "results": [{"page": len(calls)}],
                "next": f"/api/v1/projects/?page={len(calls) + 1}",
            },
        )

    client = FlagsmithClient(
        "https://api.flagsmith.com",
        "pagination-test-secret",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(FlagsmithInvalidResponseError, match="page limit") as error:
        await client.get_all("/api/v1/projects/")

    assert len(calls) == 2
    assert "pagination-test-secret" not in str(error.value)


@pytest.mark.asyncio
async def test_get_all_enforces_maximum_accumulated_results(monkeypatch):
    monkeypatch.setattr(flagsmith_client_module, "MAX_PAGINATION_RESULTS", 3)
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url)
        if len(calls) == 1:
            return httpx.Response(
                200,
                json={
                    "results": [{"id": 1}, {"id": 2}],
                    "next": "/api/v1/projects/?page=2",
                },
            )
        return httpx.Response(
            200,
            json={"results": [{"id": 3}, {"id": 4}], "next": None},
        )

    client = FlagsmithClient(
        "https://api.flagsmith.com",
        "pagination-test-secret",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(FlagsmithInvalidResponseError, match="result limit") as error:
        await client.get_all("/api/v1/projects/")

    assert len(calls) == 2
    assert "pagination-test-secret" not in str(error.value)


@pytest.mark.asyncio
async def test_get_all_enforces_overall_pagination_time_budget(monkeypatch):
    monkeypatch.setattr(
        flagsmith_client_module,
        "MAX_PAGINATION_DURATION_SECONDS",
        0.01,
    )
    client = FlagsmithClient("https://api.flagsmith.com", "pagination-test-secret")

    async def slow_page(_path, **_kwargs):
        await asyncio.sleep(0.1)
        return {"results": [], "next": None}

    monkeypatch.setattr(client, "get_json", slow_page)

    with pytest.raises(FlagsmithUnavailableError, match="time budget") as error:
        await client.get_all("/api/v1/projects/")

    assert "pagination-test-secret" not in str(error.value)


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Content-Length": "1"},
        {"Content-Length": "not-a-number"},
    ],
)
@pytest.mark.asyncio
async def test_get_all_stops_streaming_oversized_page_before_json_parsing(
    monkeypatch, headers
):
    monkeypatch.setattr(flagsmith_client_module, "MAX_PAGINATION_RESPONSE_BYTES", 32)
    stream = _ChunkedResponseStream(
        [b"x" * 20, b"secret-response-body" * 2, b"unread"],
    )
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, headers=headers, stream=stream)

    client = FlagsmithClient(
        "https://api.flagsmith.com",
        "pagination-test-secret",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(FlagsmithInvalidResponseError) as error:
        await client.get_all("/api/v1/projects/")

    assert len(requests) == 1
    assert stream.yielded_chunks == 2
    assert "pagination-test-secret" not in str(error.value)
    assert "secret-response-body" not in str(error.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("extra_bytes", [0, 1])
async def test_get_all_response_byte_limit_boundary(monkeypatch, extra_bytes):
    limit = 32
    monkeypatch.setattr(flagsmith_client_module, "MAX_PAGINATION_RESPONSE_BYTES", limit)
    prefix = b'{"results":[],"next":null}'
    body = prefix + b" " * (limit - len(prefix) + extra_bytes)
    stream = _ChunkedResponseStream([body[:16], body[16:]])
    client = FlagsmithClient(
        "https://api.flagsmith.com",
        "pagination-test-secret",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, stream=stream),
        ),
    )

    if extra_bytes:
        with pytest.raises(FlagsmithInvalidResponseError, match="byte limit"):
            await client.get_all("/api/v1/projects/")
    else:
        assert await client.get_all("/api/v1/projects/") == []


@pytest.mark.asyncio
async def test_paginated_reads_reject_compressed_responses_before_decoding():
    expanded_body = (
        b'{"results":[{"secret":"secret-response-body"}],"next":null}'
        + b" " * (1024 * 1024)
    )
    stream = _ChunkedResponseStream([gzip.compress(expanded_body)])
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            headers={"Content-Encoding": "gzip"},
            stream=stream,
        )

    client = FlagsmithClient(
        "https://api.flagsmith.com",
        "pagination-test-secret",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(FlagsmithInvalidResponseError) as error:
        await client.get_all("/api/v1/projects/")

    assert len(requests) == 1
    assert requests[0].headers["Accept-Encoding"] == "identity"
    assert stream.yielded_chunks == 0
    assert "pagination-test-secret" not in str(error.value)
    assert "secret-response-body" not in str(error.value)


@pytest.mark.asyncio
async def test_get_all_does_not_trust_large_content_length_over_actual_body():
    client = FlagsmithClient(
        "https://api.flagsmith.com",
        "pagination-test-secret",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                headers={"Content-Length": "1000000"},
                json={"results": [{"id": 1}], "next": None},
            )
        ),
    )

    assert await client.get_all("/api/v1/projects/") == [{"id": 1}]


@pytest.mark.asyncio
async def test_successful_reads_use_verified_paths_and_auth_header():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path == "/api/v1/projects/":
            return httpx.Response(200, json=[{"id": 12, "name": "Demo", "uuid": "abc"}])
        if request.url.path == "/api/v1/projects/12/environments/":
            return httpx.Response(200, json=[{"id": 3, "uuid": "env-uuid", "name": "Development", "api_key": "must-not-leak", "project": 12}])
        if request.url.path == "/api/v1/environments/get-by-uuid/env-uuid/":
            return httpx.Response(200, json={"id": 3, "uuid": "env-uuid", "name": "Development", "api_key": "must-not-leak", "project": 12, "description": "Test"})
        if request.url.path == "/api/v1/projects/12/features/":
            return httpx.Response(200, json={"count": 1, "next": None, "results": [{"id": 8, "name": "new_checkout", "description": "Checkout", "type": "STANDARD", "initial_value": "off"}]})
        if request.url.path == "/api/v1/projects/12/features/8/":
            return httpx.Response(200, json={"id": 8, "name": "new_checkout", "type": "STANDARD"})
        return httpx.Response(404)

    adapter = make_adapter(handler)
    assert await adapter.verify_authentication()
    assert (await adapter.list_projects())[0].id == "12"
    environment_summary = (await adapter.list_environments("12"))[0]
    environment_info = await adapter.get_environment("env-uuid")
    assert environment_summary.id == "env-uuid"
    assert environment_info.project_id == "12"
    assert "must-not-leak" not in str(environment_summary.model_dump())
    assert "must-not-leak" not in str(environment_info.model_dump())
    flags = await adapter.list_flags("env-uuid")
    assert flags[0].name == "new_checkout"
    assert (await adapter.get_flag("12", "8")).id == "8"
    assert "must-not-leak" not in str(flags)
    assert all(r.headers["Authorization"] == "Api-Key unit-test-secret" for r in calls)
    assert all("unit-test-secret" not in str(r.url) for r in calls)


@pytest.mark.parametrize(("status", "exception"), [
    (401, FlagsmithAuthenticationError), (403, FlagsmithPermissionError),
    (404, FlagsmithNotFoundError), (429, FlagsmithRateLimitError),
    (503, FlagsmithUnavailableError),
])
@pytest.mark.asyncio
async def test_upstream_error_mapping(status, exception):
    client = FlagsmithClient("https://api.flagsmith.com", "secret", transport=httpx.MockTransport(lambda _: httpx.Response(status, text="sensitive upstream body")))
    with pytest.raises(exception) as error:
        await client.get_json("/api/v1/projects/")
    assert "sensitive upstream body" not in str(error.value)


@pytest.mark.asyncio
async def test_missing_credential_fails_clearly():
    client = FlagsmithClient("https://api.flagsmith.com", None)
    with pytest.raises(Exception, match="credentials are not configured"):
        await client.get_json("/api/v1/projects/")


@pytest.mark.asyncio
async def test_invalid_upstream_shape_is_rejected():
    adapter = make_adapter(lambda _: httpx.Response(200, json={"unexpected": True}))
    with pytest.raises(FlagsmithInvalidResponseError):
        await adapter.list_projects()


@pytest.mark.asyncio
async def test_sanitized_live_environment_shape_maps_without_api_key():
    fixture_path = Path(__file__).parent / "fixtures" / "flagsmith_project_environments.sanitized.json"
    payload = json.loads(fixture_path.read_text(encoding="utf-8"))
    assert isinstance(payload, list)
    assert "uuid" in payload[0] and "project" in payload[0]
    assert "api_key" not in payload[0]

    adapter = make_adapter(lambda _: httpx.Response(200, json=payload))
    environments = await adapter.list_environments("101")
    assert len(environments) == 1
    assert environments[0].id == "00000000-0000-4000-8000-000000000001"
    assert environments[0].name == "Development"
    assert environments[0].project_id == "101"


@pytest.mark.asyncio
async def test_timeout_is_sanitized():
    def timeout(_: httpx.Request):
        raise httpx.ReadTimeout("secret=do-not-leak")
    client = FlagsmithClient("https://api.flagsmith.com", "do-not-leak", transport=httpx.MockTransport(timeout))
    with pytest.raises(FlagsmithUnavailableError) as error:
        await client.get_json("/api/v1/projects/")
    assert "do-not-leak" not in str(error.value)


def test_api_missing_credential_and_health_endpoints():
    app = create_app(Settings(flagsmith_api_key=None))
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok", "service": "experimentops"}
        result = client.get("/api/v1/connections/flagsmith/status").json()
        assert result == {"configured": False, "authenticated": False, "message": "Flagsmith API credentials are not configured"}


def test_connection_status_reports_bad_credentials_without_leaking_upstream_detail():
    adapter = make_adapter(lambda _: httpx.Response(401, text="credential=private"))
    app = create_app(Settings(flagsmith_api_key="private"), adapter=adapter)
    with TestClient(app) as client:
        result = client.get("/api/v1/connections/flagsmith/status")
    assert result.status_code == 200
    assert result.json()["authenticated"] is False
    assert "private" not in result.text


def test_routes_map_authentication_errors_and_do_not_disclose_secrets(caplog):
    adapter = make_adapter(lambda _: httpx.Response(401, text="secret=upstream"), api_key="never-log-this")
    app = create_app(Settings(flagsmith_api_key="never-log-this"), adapter=adapter)
    with TestClient(app) as client, caplog.at_level(logging.WARNING):
        response = client.get("/api/v1/flagsmith/projects")
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "FLAGSMITH_AUTHENTICATION_FAILED"
    assert response.headers["X-Request-ID"] == response.json()["request_id"]
    assert "never-log-this" not in caplog.text
    assert "secret=upstream" not in response.text
