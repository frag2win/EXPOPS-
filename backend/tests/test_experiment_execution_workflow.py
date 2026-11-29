from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.dependencies import get_flagsmith_adapter, get_flagsmith_write_adapter
from app.core.config import Settings
from app.db.base import Base
import app.db.models  # noqa: F401
from app.db.runtime import DatabaseRuntime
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
from app.integrations.flagsmith.adapter import FlagsmithAdapter
from app.integrations.flagsmith.client import FlagsmithClient
from app.integrations.flagsmith.write_adapter import FlagsmithWriteAdapter
from app.integrations.flagsmith.write_client import FlagsmithWriteClient
from app.services.experiment_planning import FlagsmithPrerequisiteInspector
from app.main import create_app
from app.persistence.experiment_decisions import (
    build_revalidation_snapshot,
    record_plan_decision,
    rejection_revalidation_snapshot,
)
from app.persistence.experiment_executions import (
    create_execution_intent,
    get_execution,
    transition_execution_state,
)
from app.persistence.experiment_plans import append_plan_version, create_plan

OWNER = "m53-test-owner"


@pytest.fixture
async def sqlite_runtime():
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
    runtime = DatabaseRuntime(engine=engine, session_factory=factory)
    try:
        yield runtime
    finally:
        await runtime.dispose()


def _spec_and_plan(name: str = "M5.3 Checkout") -> tuple[ExperimentPlanResponse, ValidationReport]:
    specification = ExperimentSpecification.model_validate({
        "name": name,
        "description": "Controlled execution test plan.",
        "hypothesis": "Simplified checkout increases purchases.",
        "project": "project-id",
        "environment": "environment-id",
        "feature_key": "checkout_simplified",
        "variants": [
            {"key": "control", "role": "control", "value": False, "allocation": "70"},
            {"key": "simplified", "role": "treatment", "value": True, "allocation": "30"},
        ],
        "primary_metric": {
            "name": "Purchases",
            "event_name": "purchase_completed",
            "aggregation": "occurrence",
            "direction": "up",
        },
        "instrumentation": {
            "sdk_readiness": "ready",
            "sdk_evidence": "Test fixture",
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
            source="test-fixture",
            message=f"{prereq} ok",
            evidence=f"{prereq}-ev",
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
        summary="Ready.",
        specification=specification,
        external_prerequisites=prerequisites,
    )
    return (
        ExperimentPlanResponse(
            plan=ExperimentPlan(summary="Proposal.", specification=specification),
            validation=report,
        ),
        report,
    )


def _mock_read_adapter(*, feature_exists: bool = True) -> FlagsmithAdapter:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/projects/":
            return httpx.Response(200, json=[{"id": 1, "name": "project-id", "uuid": "p-uuid"}])
        if request.url.path == "/api/v1/projects/1/environments/":
            return httpx.Response(200, json=[{"id": 2, "uuid": "environment-id", "name": "Development", "project": 1}])
        if request.url.path == "/api/v1/environments/get-by-uuid/environment-id/":
            return httpx.Response(200, json={"uuid": "environment-id", "name": "Development", "project": 1})
        if request.url.path == "/api/v1/projects/1/features/":
            if not feature_exists:
                return httpx.Response(200, json=[])
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 10,
                        "name": "checkout_simplified",
                        "type": "MULTIVARIATE",
                        "multivariate_options": [
                            {
                                "id": 100,
                                "key": "control",
                                "type": "bool",
                                "boolean_value": False,
                                "default_percentage_allocation": 70.0,
                            },
                            {
                                "id": 101,
                                "key": "simplified",
                                "type": "bool",
                                "boolean_value": True,
                                "default_percentage_allocation": 10.0,
                            },
                        ],
                    }
                ],
            )
        raise AssertionError(f"Unexpected read call: {request.method} {request.url}")

    return FlagsmithAdapter(
        FlagsmithClient("https://api.flagsmith.com", "read-key", transport=httpx.MockTransport(handler))
    )


async def _seed_approved_plan(runtime: DatabaseRuntime, owner: str = OWNER):
    principal = Principal(subject=owner)
    plan_response, report = _spec_and_plan()
    async with runtime.session_factory() as session:
        async with session.begin():
            identity, version = await create_plan(session, principal, plan_response)
    revalidation = build_revalidation_snapshot(
        identity.id, version.version, version.content_hash, report,
    )
    decision, _ = await record_plan_decision(
        runtime.session_factory,
        principal=principal,
        plan_id=identity.id,
        plan_version=version.version,
        content_hash=version.content_hash,
        decision_type=DecisionType.APPROVED,
        idempotency_key=f"approve-{uuid4().hex}",
        revalidation=revalidation,
    )
    return principal, identity, version, decision


def _build_client(
    runtime: DatabaseRuntime,
    *,
    read_adapter: FlagsmithAdapter,
    write_adapter: FlagsmithWriteAdapter,
    owner: str = OWNER,
) -> AsyncClient:
    settings = Settings(
        _env_file=None,
        local_owner_subject=owner,
        flagsmith_api_key="read-key",
        flagsmith_write_api_key="write-key" if write_adapter.configured else None,
    )
    app = create_app(settings, adapter=read_adapter)
    app.state.database_runtime = runtime
    app.dependency_overrides[get_flagsmith_adapter] = lambda: read_adapter
    app.dependency_overrides[get_flagsmith_write_adapter] = lambda: write_adapter
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://experimentops.test")


async def test_execute_succeeds_verifies_get_and_replays_idempotently(sqlite_runtime, monkeypatch):
    orig_inspect = FlagsmithPrerequisiteInspector.inspect

    async def _inspect_with_warehouse(self, spec):
        snap = await orig_inspect(self, spec)
        if snap.feature_experiment_status == ReadinessStatus.AVAILABLE:
            snap.warehouse_status = ReadinessStatus.AVAILABLE
            snap.warehouse_message = "Test-only verified warehouse."
            snap.warehouse_evidence = "warehouse-ev"
        return snap

    monkeypatch.setattr(FlagsmithPrerequisiteInspector, "inspect", _inspect_with_warehouse)

    _, identity, version, decision = await _seed_approved_plan(sqlite_runtime)
    write_calls = []
    status_observed_at_write = []

    def write_handler(request: httpx.Request) -> httpx.Response:
        write_calls.append((request.method, request.url.path))
        if request.method == "PATCH":
            return httpx.Response(200, json={"id": 101})
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "id": 10,
                    "name": "checkout_simplified",
                    "type": "MULTIVARIATE",
                    "multivariate_options": [
                        {
                            "id": 100,
                            "key": "control",
                            "type": "bool",
                            "boolean_value": False,
                            "default_percentage_allocation": 70.0,
                        },
                        {
                            "id": 101,
                            "key": "simplified",
                            "type": "bool",
                            "boolean_value": True,
                            "default_percentage_allocation": 30.0,
                        },
                    ],
                },
            )
        raise AssertionError(f"Unexpected write: {request.method} {request.url}")

    inner_write = FlagsmithWriteAdapter(
        FlagsmithWriteClient("https://api.flagsmith.com", "write-key", transport=httpx.MockTransport(write_handler))
    )

    class _CheckingWriteAdapter:
        configured = True

        async def apply_multivariate_option(self, req):
            async with sqlite_runtime.session_factory() as session:
                row_status = await session.scalar(
                    text("SELECT status FROM experiment_plan_executions WHERE plan_id = :id"),
                    {"id": str(identity.id).replace("-", "")},
                )
                status_observed_at_write.append(row_status)
            return await inner_write.apply_multivariate_option(req)

    async with _build_client(
        sqlite_runtime,
        read_adapter=_mock_read_adapter(),
        write_adapter=_CheckingWriteAdapter(),  # type: ignore[arg-type]
    ) as client:
        resp = await client.post(
            f"/api/v1/experiments/plans/{identity.id}/versions/{version.version}/execute",
            headers={"Idempotency-Key": "exec-key-1"},
            json={"decision_id": str(decision.id), "content_hash": version.content_hash},
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["status"] == "SUCCEEDED"
        assert status_observed_at_write == ["IN_PROGRESS"]
        assert len(body["audit_trail"]) == 3
        assert [a["event_type"] for a in body["audit_trail"]] == [
            "EXECUTION_CREATED",
            "EXECUTION_STARTED",
            "EXECUTION_SUCCEEDED",
        ]
        assert write_calls == [
            ("PATCH", "/api/v1/projects/1/features/10/mv-options/101/"),
            ("GET", "/api/v1/projects/1/features/10/"),
        ]

        # Idempotent replay returns 200 without any additional Flagsmith writes
        replay = await client.post(
            f"/api/v1/experiments/plans/{identity.id}/versions/{version.version}/execute",
            headers={"Idempotency-Key": "exec-key-1"},
            json={"decision_id": str(decision.id), "content_hash": version.content_hash},
        )
        assert replay.status_code == 200
        assert replay.json()["id"] == body["id"]
        assert len(write_calls) == 2

        # Reusing idempotency key with different content returns 409
        conflict_key = await client.post(
            f"/api/v1/experiments/plans/{identity.id}/versions/{version.version}/execute",
            headers={"Idempotency-Key": "exec-key-1"},
            json={"decision_id": str(decision.id), "content_hash": "0" * 64},
        )
        assert conflict_key.status_code == 409

        # Second attempt for same plan version with new key returns 409
        conflict_ver = await client.post(
            f"/api/v1/experiments/plans/{identity.id}/versions/{version.version}/execute",
            headers={"Idempotency-Key": "exec-key-2"},
            json={"decision_id": str(decision.id), "content_hash": version.content_hash},
        )
        assert conflict_ver.status_code == 409


async def test_execute_rejects_missing_credential_foreign_owner_bad_approval_and_stale_version(sqlite_runtime):
    _, identity, version, decision = await _seed_approved_plan(sqlite_runtime)
    no_write_adapter = FlagsmithWriteAdapter(FlagsmithWriteClient("https://api.flagsmith.com", None))

    async with _build_client(
        sqlite_runtime,
        read_adapter=_mock_read_adapter(),
        write_adapter=no_write_adapter,
    ) as client:
        missing_cred = await client.post(
            f"/api/v1/experiments/plans/{identity.id}/versions/{version.version}/execute",
            headers={"Idempotency-Key": "missing-cred"},
            json={"decision_id": str(decision.id), "content_hash": version.content_hash},
        )
        assert missing_cred.status_code == 503

    ok_write_adapter = FlagsmithWriteAdapter(FlagsmithWriteClient("https://api.flagsmith.com", "write-key"))

    # Foreign owner gets 404
    async with _build_client(
        sqlite_runtime,
        read_adapter=_mock_read_adapter(),
        write_adapter=ok_write_adapter,
        owner="foreign-owner",
    ) as foreign_client:
        foreign_resp = await foreign_client.post(
            f"/api/v1/experiments/plans/{identity.id}/versions/{version.version}/execute",
            headers={"Idempotency-Key": "foreign-exec"},
            json={"decision_id": str(decision.id), "content_hash": version.content_hash},
        )
        assert foreign_resp.status_code == 404

        query_override = await foreign_client.post(
            f"/api/v1/experiments/plans/{identity.id}/versions/{version.version}/execute?owner_subject={OWNER}",
            headers={"Idempotency-Key": "override-exec"},
            json={"decision_id": str(decision.id), "content_hash": version.content_hash},
        )
        assert query_override.status_code == 422

    # Mismatched hash / missing approval -> 422
    async with _build_client(
        sqlite_runtime,
        read_adapter=_mock_read_adapter(),
        write_adapter=ok_write_adapter,
    ) as client:
        bad_hash = await client.post(
            f"/api/v1/experiments/plans/{identity.id}/versions/{version.version}/execute",
            headers={"Idempotency-Key": "bad-hash"},
            json={"decision_id": str(decision.id), "content_hash": "f" * 64},
        )
        assert bad_hash.status_code == 422

        # Stale version after v2 appended -> 409
        plan_v2, _ = _spec_and_plan("M5.3 Checkout v2")
        async with sqlite_runtime.session_factory() as session:
            async with session.begin():
                await append_plan_version(session, identity.id, Principal(subject=OWNER), plan_v2)

        stale = await client.post(
            f"/api/v1/experiments/plans/{identity.id}/versions/1/execute",
            headers={"Idempotency-Key": "stale-v1"},
            json={"decision_id": str(decision.id), "content_hash": version.content_hash},
        )
        assert stale.status_code == 409


async def test_revalidation_failure_transitions_pending_to_failed_with_zero_writes(sqlite_runtime):
    _, identity, version, decision = await _seed_approved_plan(sqlite_runtime)
    write_attempts = 0

    def write_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal write_attempts
        write_attempts += 1
        return httpx.Response(200, json={})

    write_adapter = FlagsmithWriteAdapter(
        FlagsmithWriteClient("https://api.flagsmith.com", "write-key", transport=httpx.MockTransport(write_handler))
    )
    async with _build_client(
        sqlite_runtime,
        read_adapter=_mock_read_adapter(feature_exists=False),
        write_adapter=write_adapter,
    ) as client:
        resp = await client.post(
            f"/api/v1/experiments/plans/{identity.id}/versions/{version.version}/execute",
            headers={"Idempotency-Key": "reval-fail"},
            json={"decision_id": str(decision.id), "content_hash": version.content_hash},
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["status"] == "FAILED"
        assert body["failure_code"] == "PRE_EXECUTION_REVALIDATION_FAILED"
        assert write_attempts == 0


async def test_timeout_and_mismatch_persist_partial_failure_without_retries(sqlite_runtime, monkeypatch):
    orig_inspect = FlagsmithPrerequisiteInspector.inspect

    async def _inspect_with_warehouse(self, spec):
        snap = await orig_inspect(self, spec)
        if snap.feature_experiment_status == ReadinessStatus.AVAILABLE:
            snap.warehouse_status = ReadinessStatus.AVAILABLE
            snap.warehouse_message = "Test-only verified warehouse."
            snap.warehouse_evidence = "warehouse-ev"
        return snap

    monkeypatch.setattr(FlagsmithPrerequisiteInspector, "inspect", _inspect_with_warehouse)

    for mode in ("timeout", "mismatch"):
        _, identity, version, decision = await _seed_approved_plan(
            sqlite_runtime, owner=f"owner-{mode}",
        )
        attempts = 0

        def write_handler(request: httpx.Request) -> httpx.Response:
            nonlocal attempts
            attempts += 1
            if mode == "timeout":
                raise httpx.ReadTimeout("timeout after send")
            if request.method == "PATCH":
                return httpx.Response(200, json={"id": 101})
            return httpx.Response(
                200,
                json={
                    "id": 10,
                    "name": "checkout_simplified",
                    "type": "MULTIVARIATE",
                    "multivariate_options": [
                        {
                            "id": 101,
                            "key": "simplified",
                            "type": "bool",
                            "boolean_value": True,
                            "default_percentage_allocation": 10.0,
                        }
                    ],
                },
            )

        write_adapter = FlagsmithWriteAdapter(
            FlagsmithWriteClient("https://api.flagsmith.com", "write-key", transport=httpx.MockTransport(write_handler))
        )
        async with _build_client(
            sqlite_runtime,
            read_adapter=_mock_read_adapter(),
            write_adapter=write_adapter,
            owner=f"owner-{mode}",
        ) as client:
            resp = await client.post(
                f"/api/v1/experiments/plans/{identity.id}/versions/{version.version}/execute",
                headers={"Idempotency-Key": f"exec-{mode}"},
                json={"decision_id": str(decision.id), "content_hash": version.content_hash},
            )
            assert resp.status_code == 201
            body = resp.json()
            assert body["status"] == "PARTIAL_FAILURE"
            assert attempts == (1 if mode == "timeout" else 2)

            # Cannot retry PARTIAL_FAILURE
            retry = await client.post(
                f"/api/v1/experiments/plans/{identity.id}/versions/{version.version}/execute",
                headers={"Idempotency-Key": f"retry-{mode}"},
                json={"decision_id": str(decision.id), "content_hash": version.content_hash},
            )
            assert retry.status_code == 409
