import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.dependencies import get_flagsmith_adapter
from app.core.config import Settings
from app.core.request_limits import (
    MAX_EXPERIMENT_SPECIFICATION_BODY_BYTES,
    MAX_PLAN_DECISION_BODY_BYTES,
    MAX_EXPERIMENT_DRAFT_BODY_BYTES,
    RequestBodySizeLimitMiddleware,
)
from app.domain.experiments.draft_models import (
    ExperimentDraftRequest,
    GeneratedDraftContent,
    GeneratedSpecification,
    GeneratedVariant,
)
from app.domain.experiments.models import (
    BoundedExperimentSpecification,
    BoundedVariantSpecification,
    ExperimentSpecification,
    MAX_VARIANT_INTEGER_MAGNITUDE,
)
from app.domain.experiments.decision_models import RejectionRequest
from app.llm.factory import get_structured_output_provider
from app.main import create_app


class _Provider:
    provider_name = "test"
    model_name = "test-model"

    def __init__(self):
        self.calls = 0

    async def generate(self, *, instructions, input_text, schema):
        self.calls += 1
        raise AssertionError("Gemini must not be called for invalid requests")


class _Adapter:
    class _Client:
        async def close(self):
            return None

    client = _Client()


def _draft_app(provider):
    adapter = _Adapter()
    app = create_app(
        Settings(_env_file=None, local_owner_subject="request-limit-test"),
        adapter=adapter,
    )
    app.dependency_overrides[get_structured_output_provider] = lambda: provider
    app.dependency_overrides[get_flagsmith_adapter] = lambda: adapter
    return app


def _asgi_scope(path, headers, method="POST"):
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "root_path": "",
        "headers": headers,
        "client": ("test-client", 1234),
        "server": ("test-server", 80),
    }


async def _invoke_size_middleware(path, headers, chunks, method="POST"):
    messages = iter([
        {
            "type": "http.request",
            "body": chunk,
            "more_body": index < len(chunks) - 1,
        }
        for index, chunk in enumerate(chunks)
    ])
    sent = []
    downstream_body = bytearray()
    receive_count = 0

    async def receive():
        nonlocal receive_count
        receive_count += 1
        try:
            return next(messages)
        except StopIteration:
            return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    async def downstream(scope, receive, send):
        while True:
            message = await receive()
            if message["type"] != "http.request":
                break
            downstream_body.extend(message.get("body", b""))
            if not message.get("more_body", False):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"accepted"})

    middleware = RequestBodySizeLimitMiddleware(downstream)
    await middleware(_asgi_scope(path, headers, method), receive, send)
    response_start = next(message for message in sent if message["type"] == "http.response.start")
    response_body = b"".join(
        message.get("body", b"")
        for message in sent
        if message["type"] == "http.response.body"
    )
    return response_start["status"], response_body, bytes(downstream_body), receive_count


@pytest.mark.parametrize(
    "path",
    ["/api/v1/experiments/draft", "/api/v1/experiments/drafts"],
)
def test_oversized_draft_bodies_are_rejected_before_provider_call(path):
    provider = _Provider()
    body = b'{"request":"' + b"x" * MAX_EXPERIMENT_DRAFT_BODY_BYTES + b'"}'

    with TestClient(_draft_app(provider)) as client:
        response = client.post(path, content=body, headers={"content-type": "application/json"})

    assert response.status_code == 413
    assert response.json() == {
        "error": {
            "code": "REQUEST_TOO_LARGE",
            "message": "Experiment draft request exceeds the 32 KiB limit.",
        }
    }
    assert provider.calls == 0


def test_chunked_oversized_draft_body_is_rejected_before_provider_call():
    provider = _Provider()
    chunks = iter([
        b'{"request":"',
        b"x" * (MAX_EXPERIMENT_DRAFT_BODY_BYTES // 2),
        b"x" * (MAX_EXPERIMENT_DRAFT_BODY_BYTES // 2),
        b'"}',
    ])

    with TestClient(_draft_app(provider)) as client:
        response = client.post(
            "/api/v1/experiments/draft",
            content=chunks,
            headers={"content-type": "application/json"},
        )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "REQUEST_TOO_LARGE"
    assert provider.calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "headers",
    [
        [],
        [(b"content-length", b"1")],
        [(b"content-length", b"not-a-number")],
        [(b"transfer-encoding", b"chunked")],
    ],
)
async def test_actual_body_size_is_enforced_without_trusting_length_headers(headers):
    oversized_chunks = [
        b"x" * (MAX_EXPERIMENT_DRAFT_BODY_BYTES // 2),
        b"x" * (MAX_EXPERIMENT_DRAFT_BODY_BYTES // 2 + 1),
    ]

    status, body, downstream, receive_count = await _invoke_size_middleware(
        "/api/v1/experiments/draft",
        headers,
        oversized_chunks,
    )

    assert status == 413
    assert json.loads(body)["error"]["code"] == "REQUEST_TOO_LARGE"
    assert downstream == b""
    assert receive_count == 2


@pytest.mark.asyncio
async def test_body_at_limit_is_delivered_once_to_downstream():
    body = b"x" * MAX_EXPERIMENT_DRAFT_BODY_BYTES

    status, response_body, downstream, _ = await _invoke_size_middleware(
        "/api/v1/experiments/drafts",
        [],
        [body],
    )

    assert status == 200
    assert response_body == b"accepted"
    assert downstream == body


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "max_bytes"),
    [
        ("/api/v1/experiments/draft", MAX_EXPERIMENT_DRAFT_BODY_BYTES),
        ("/api/v1/experiments/drafts", MAX_EXPERIMENT_DRAFT_BODY_BYTES),
        ("/api/v1/experiments/validate", MAX_EXPERIMENT_SPECIFICATION_BODY_BYTES),
        ("/api/v1/experiments/plan", MAX_EXPERIMENT_SPECIFICATION_BODY_BYTES),
        ("/api/v1/experiments/plans", MAX_EXPERIMENT_SPECIFICATION_BODY_BYTES),
        (
            "/api/v1/experiments/plans/plan-id/versions",
            MAX_EXPERIMENT_SPECIFICATION_BODY_BYTES,
        ),
        (
            "/api/v1/experiments/plans/plan-id/versions/1/approve",
            MAX_PLAN_DECISION_BODY_BYTES,
        ),
        (
            "/api/v1/experiments/plans/plan-id/versions/1/reject",
            MAX_PLAN_DECISION_BODY_BYTES,
        ),
    ],
)
async def test_json_endpoint_classes_reject_their_route_specific_limit(path, max_bytes):
    status, body, downstream, receive_count = await _invoke_size_middleware(
        path,
        [],
        [b"x" * max_bytes, b"x", b"unread"],
    )

    assert status == 413
    assert json.loads(body)["error"]["code"] == "REQUEST_TOO_LARGE"
    assert downstream == b""
    assert receive_count == 2


@pytest.mark.asyncio
async def test_structured_route_accepts_a_body_at_its_policy_limit():
    body = b"x" * MAX_EXPERIMENT_SPECIFICATION_BODY_BYTES

    status, response_body, downstream, _ = await _invoke_size_middleware(
        "/api/v1/experiments/plan",
        [(b"content-length", str(len(body) + 1).encode("ascii"))],
        [body],
    )

    assert status == 200
    assert response_body == b"accepted"
    assert downstream == body


@pytest.mark.asyncio
async def test_maximum_bounded_specification_fits_structured_wire_limit():
    control = "\x01"
    metric = {
        "name": control * 200,
        "event_name": control * 255,
        "aggregation": control * 64,
        "direction": control * 32,
    }
    specification = BoundedExperimentSpecification.model_validate(
        {
            "name": control * 200,
            "description": control * 4_000,
            "hypothesis": control * 2_000,
            "project": control * 255,
            "environment": control * 255,
            "feature_key": control * 255,
            "feature_id": control * 255,
            "variants": [
                {"key": control * 255, "value": control * 1_000}
                for _ in range(20)
            ],
            "primary_metric": metric,
            "secondary_metrics": [metric for _ in range(19)],
            "instrumentation": {
                "sdk_evidence": control * 4_000,
                "exposure_identity_strategy": control * 1_000,
                "conversion_identity_strategy": control * 1_000,
            },
        }
    )
    body = json.dumps(
        specification.model_dump(mode="json", exclude_none=True),
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("ascii")
    assert len(body) > 128 * 1024
    assert len(body) <= MAX_EXPERIMENT_SPECIFICATION_BODY_BYTES

    status, _, downstream, _ = await _invoke_size_middleware(
        "/api/v1/experiments/plan",
        [],
        [body],
    )

    assert status == 200
    assert downstream == body


@pytest.mark.asyncio
async def test_maximum_rejection_reason_fits_decision_wire_limit():
    payload = RejectionRequest(reason="\x01" * 2_000)
    body = json.dumps(
        payload.model_dump(mode="json"),
        ensure_ascii=True,
        separators=(",", ":"),
    ).encode("ascii")
    assert len(body) > 4 * 1024
    assert len(body) <= MAX_PLAN_DECISION_BODY_BYTES

    status, _, downstream, _ = await _invoke_size_middleware(
        "/api/v1/experiments/plans/plan-id/versions/1/reject",
        [],
        [body],
    )

    assert status == 200
    assert downstream == body


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "method"),
    [
        ("/api/v1/flagsmith/projects", "POST"),
        ("/api/v1/experiments/plan", "GET"),
    ],
)
async def test_non_mutating_or_unrelated_paths_are_not_given_wrong_policy(path, method):
    body = b"x" * (MAX_EXPERIMENT_SPECIFICATION_BODY_BYTES + 1)

    status, response_body, downstream, _ = await _invoke_size_middleware(
        path,
        [],
        [body],
        method,
    )

    assert status == 200
    assert response_body == b"accepted"
    assert downstream == body


@pytest.mark.parametrize("endpoint", ["draft", "drafts"])
def test_invalid_nested_specification_does_not_invoke_provider(endpoint):
    provider = _Provider()
    app = _draft_app(provider)
    too_many_variants = [{"key": f"variant-{index}"} for index in range(21)]

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/experiments/{endpoint}",
            json={
                "request": "Test a feature.",
                "provided_specification": {"variants": too_many_variants},
            },
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "REQUEST_VALIDATION_FAILED"
    assert response.json()["error"]["issues"][0]["message"] == (
        "Collection exceeds the maximum permitted item count."
    )
    assert "variant-0" not in response.text
    assert provider.calls == 0


@pytest.mark.parametrize("endpoint", ["draft", "drafts"])
@pytest.mark.parametrize(
    "specification",
    [
        {"primary_metric": {}, "secondary_metrics": [{} for _ in range(20)]},
        {"hypothesis": "x" * 2_001},
    ],
)
def test_excessive_metrics_and_nested_text_do_not_invoke_provider(endpoint, specification):
    provider = _Provider()

    with TestClient(_draft_app(provider)) as client:
        response = client.post(
            f"/api/v1/experiments/{endpoint}",
            json={
                "request": "Test a feature.",
                "provided_specification": specification,
            },
        )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "REQUEST_VALIDATION_FAILED"
    assert provider.calls == 0


def test_draft_request_limits_combined_provided_and_confirmed_structures():
    provided = BoundedExperimentSpecification(
        variants=[{} for _ in range(10)],
    )
    confirmed = BoundedExperimentSpecification(
        variants=[{} for _ in range(11)],
    )

    with pytest.raises(ValidationError, match="variants combined"):
        ExperimentDraftRequest(
            request="A bounded request",
            provided_specification=provided,
            confirmed_specification=confirmed,
        )


def test_new_input_specification_limits_variants_and_total_metrics():
    with pytest.raises(ValidationError):
        BoundedExperimentSpecification(variants=[{} for _ in range(21)])

    with pytest.raises(ValidationError, match="at most 20 metrics"):
        BoundedExperimentSpecification(
            primary_metric={},
            secondary_metrics=[{} for _ in range(20)],
        )


def test_experiment_specification_limits_event_references():
    with pytest.raises(ValidationError, match="event references"):
        BoundedExperimentSpecification(
            primary_metric={"event_name": "primary"},
            secondary_metrics=[{"event_name": f"secondary-{index}"} for index in range(18)],
            instrumentation={
                "exposure_event_requirement": "exposure",
                "conversion_event_name": "conversion",
            },
        )


def test_historical_specification_is_readable_but_rejected_as_new_plan_input():
    specification = {
        "variants": [{"key": f"legacy-{index}"} for index in range(21)],
    }

    historical = ExperimentSpecification.model_validate(specification)
    assert len(historical.variants) == 21
    with pytest.raises(ValidationError):
        BoundedExperimentSpecification.model_validate(specification)

    with TestClient(_draft_app(_Provider())) as client:
        response = client.post("/api/v1/experiments/plan", json=specification)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "REQUEST_VALIDATION_FAILED"


@pytest.mark.parametrize(
    "specification",
    [
        {"name": "x" * 201},
        {"hypothesis": "x" * 2_001},
        {"description": "x" * 4_001},
        {"project": "x" * 256},
        {"feature_key": "x" * 256},
        {"variants": [{"key": "x" * 256}]},
        {"variants": [{"value": "x" * 1_001}]},
        {"primary_metric": {"event_name": "x" * 256}},
        {"primary_metric": {"name": "x" * 201}},
        {"instrumentation": {"sdk_evidence": "x" * 4_001}},
        {"instrumentation": {"exposure_identity_strategy": "x" * 1_001}},
        {"instrumentation": {"conversion_event_name": "x" * 256}},
    ],
)
def test_experiment_specification_rejects_oversized_nested_strings(specification):
    with pytest.raises(ValidationError):
        BoundedExperimentSpecification.model_validate(specification)


def test_generated_specification_uses_the_same_collection_and_string_limits():
    with pytest.raises(ValidationError):
        GeneratedSpecification.model_validate(
            {"variants": [{} for _ in range(21)]}
        )
    with pytest.raises(ValidationError):
        GeneratedSpecification.model_validate(
            {"hypothesis": "x" * 2_001}
        )


def test_generated_draft_limits_ambiguity_collection_and_reasons():
    ambiguities = [
        {"field_path": "primary_metric.event_name", "reason": "Not specified."}
        for _ in range(51)
    ]
    with pytest.raises(ValidationError):
        GeneratedDraftContent.model_validate({
            "specification": {},
            "ambiguities": ambiguities,
        })


@pytest.mark.parametrize(
    "variant_model",
    [BoundedVariantSpecification, GeneratedVariant],
)
@pytest.mark.parametrize("non_finite_value", [float("inf"), float("nan")])
def test_variant_models_bound_allocation_precision_and_finite_values(
    variant_model, non_finite_value
):
    with pytest.raises(ValidationError):
        variant_model.model_validate({"allocation": Decimal("1e100000000")})
    with pytest.raises(ValidationError):
        variant_model.model_validate({"allocation": Decimal("1.1234567890123456789012345")})
    with pytest.raises(ValidationError):
        variant_model.model_validate({"value": non_finite_value})


@pytest.mark.parametrize(
    "value",
    [MAX_VARIANT_INTEGER_MAGNITUDE, -MAX_VARIANT_INTEGER_MAGNITUDE],
)
def test_new_input_accepts_integer_variant_magnitude_boundaries(value):
    specification = BoundedExperimentSpecification(
        variants=[{"value": value}],
    )
    assert specification.variants[0].value == value
    assert type(specification.variants[0].value) is int


@pytest.mark.parametrize(
    "value",
    [
        MAX_VARIANT_INTEGER_MAGNITUDE + 1,
        -MAX_VARIANT_INTEGER_MAGNITUDE - 1,
    ],
)
def test_new_input_rejects_integer_variant_values_above_magnitude_bound(value):
    with pytest.raises(ValidationError):
        BoundedExperimentSpecification(variants=[{"value": value}])


def test_boolean_variant_values_remain_booleans_not_integer_values():
    specification = BoundedExperimentSpecification(variants=[{"value": True}])
    assert specification.variants[0].value is True
    assert type(specification.variants[0].value) is bool


def test_allocation_precision_boundary_remains_accepted_for_new_input():
    allocation = Decimal("1.123456789012345678901234")
    variant = BoundedVariantSpecification(allocation=allocation)
    assert variant.allocation == allocation


def test_generated_metric_total_count_is_bounded():
    with pytest.raises(ValidationError, match="at most 20 metrics"):
        GeneratedSpecification.model_validate({
            "primary_metric": {},
            "secondary_metrics": [{} for _ in range(20)],
        })
