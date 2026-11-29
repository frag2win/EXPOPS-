"""Opt-in PostgreSQL integration checks for runtime and immutable plan persistence."""

import asyncio
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.api.dependencies import get_flagsmith_adapter
from app.core.config import Settings, get_settings
from app.llm.factory import get_structured_output_provider
from app.db.asyncio_runner import run_with_database_event_loop
from app.db.runtime import create_database_runtime, transaction_scope
from app.domain.experiments.draft_models import (
    ExperimentDraftResponse, FieldProvenance, GenerationMetadata, ProvenanceSource,
)
from app.domain.experiments.models import (
    ExperimentPlan, ExperimentPlanResponse, ExperimentSpecification,
    ExternalPrerequisite, PlanReadiness, PrerequisiteSnapshot, ReadinessStatus,
    ResolvedEnvironment, ResolvedFeature, ResolvedProject, ResolvedVariantOption,
    ValidationReport,
)
from app.domain.experiments.validator import validate_experiment
from app.domain.experiments.decision_models import (
    DecisionType,
)
from app.domain.identity import Principal
from app.persistence.experiment_plans import (
    LEGACY_OWNER_SUBJECT, PlanIntegrityError, append_plan_version, create_plan,
    get_plan, get_plan_version, list_plans,
)
from app.persistence.experiment_decisions import (
    DecisionConflictError,
    DecisionIdempotencyConflictError,
    build_revalidation_snapshot,
    get_idempotent_decision,
    get_owned_plan_version,
    get_plan_decision,
    get_plan_decisions,
    record_plan_decision,
    rejection_revalidation_snapshot,
)
from app.persistence.experiment_executions import (
    ExecutionConflictError,
    ExecutionIdempotencyConflictError,
    create_execution_intent,
    get_execution,
    transition_execution_state,
)
from app.domain.experiments.execution_models import ExecutionStatus
from app.llm.protocols import GenerationUsage, StructuredGeneration
from postgres_identity_guard import (
    PostgreSQLTestDatabaseSafetyError,
    integration_skip_reason,
    pin_postgres_client_environment,
    require_test_database_url,
    verify_test_database_identity,
)

_INTEGRATION_SKIP_REASON = integration_skip_reason(os.environ)
pytestmark = pytest.mark.skipif(
    _INTEGRATION_SKIP_REASON is not None,
    reason=_INTEGRATION_SKIP_REASON or "",
)


@pytest.fixture(autouse=True)
def _pin_postgres_client_environment(monkeypatch):
    pin_postgres_client_environment(
        monkeypatch.setenv,
        lambda name: monkeypatch.delenv(name, raising=False),
    )


def _principal(owner: str) -> Principal:
    return Principal(subject=owner)


def _verified_test_database_url() -> str:
    if os.getenv("EXPOPS_POSTGRES_INTEGRATION") != "1":
        raise PostgreSQLTestDatabaseSafetyError(
            "PostgreSQL integration opt-in is required; refusing to run."
        )
    database_url = require_test_database_url(os.getenv("TEST_DATABASE_URL"))
    run_with_database_event_loop(
        verify_test_database_identity(
            database_url,
            os.getenv("DATABASE_URL"),
        )
    )
    return database_url


def test_postgresql_connectivity_and_transaction_rollback():
    database_url = _verified_test_database_url()
    run_with_database_event_loop(
        _verify_postgresql_connectivity_and_transaction_rollback(database_url)
    )


async def _verify_postgresql_connectivity_and_transaction_rollback(database_url: str):
    settings = Settings(_env_file=None, database_url=database_url)
    runtime = create_database_runtime(settings.database_url)
    table_name = f"m41_rollback_{uuid4().hex}"
    try:
        async with runtime.session_factory() as session:
            async with session.begin():
                await session.execute(text("SELECT 1"))
                isolation = await session.scalar(text("SHOW transaction_isolation"))
                assert isolation == "read committed"
            with pytest.raises(RuntimeError):
                async with session.begin():
                    await session.execute(text(f'CREATE TEMP TABLE "{table_name}" (id integer)'))
                    await session.execute(text(f'INSERT INTO "{table_name}" (id) VALUES (1)'))
                    raise RuntimeError("force rollback")
            result = await session.execute(
                text("SELECT to_regclass(:table_name)"),
                {"table_name": f"pg_temp.{table_name}"},
            )
            assert result.scalar_one() is None
    finally:
        await runtime.dispose()


def test_postgresql_immutable_plan_persistence_and_concurrent_versions(monkeypatch):
    database_url = _verified_test_database_url()
    original_owner = os.getenv("LOCAL_OWNER_SUBJECT")
    owner = f"integration-owner-{uuid4()}"
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("LOCAL_OWNER_SUBJECT", owner)
    get_settings.cache_clear()
    backend_root = Path(__file__).resolve().parents[2]
    migration_config = Config(str(backend_root / "alembic.ini"))
    migration_config.set_main_option("script_location", str(backend_root / "migrations"))
    try:
        command.upgrade(migration_config, "m4_2_plans")
        legacy_id = uuid4()
        run_with_database_event_loop(
            _insert_legacy_plan(database_url, legacy_id),
        )
        command.upgrade(migration_config, "head")
        run_with_database_event_loop(
            _verify_legacy_migration(database_url, owner, legacy_id),
        )
        run_with_database_event_loop(_verify_postgresql_plan_persistence(database_url))
    finally:
        monkeypatch.setenv("DATABASE_URL", database_url)
        if original_owner is None:
            monkeypatch.delenv("LOCAL_OWNER_SUBJECT", raising=False)
        else:
            monkeypatch.setenv("LOCAL_OWNER_SUBJECT", original_owner)
        get_settings.cache_clear()


async def _insert_legacy_plan(database_url: str, plan_id):
    settings = Settings(_env_file=None, database_url=database_url)
    runtime = create_database_runtime(settings.database_url)
    created_at = datetime(2026, 1, 2, tzinfo=timezone.utc)
    updated_at = datetime(2026, 1, 3, tzinfo=timezone.utc)
    specification = {"name": "Legacy plan", "project": "project-name"}
    plan = {"summary": "Legacy snapshot", "resolved_project": {"id": "p-legacy", "name": "Project"}}
    validation = {"overall_status": "NEEDS_INPUT", "summary": "Legacy validation"}
    old_hash_payload = {
        "plan": plan,
        "validation": validation,
        "execution_enabled": False,
    }
    content_hash = hashlib.sha256(
        json.dumps(
            old_hash_payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        ).encode("utf-8")
    ).hexdigest()
    try:
        async with runtime.session_factory() as session:
            async with session.begin():
                await session.execute(
                    text(
                        """
                        INSERT INTO experiment_plans (
                            id, project_id, environment_id, version, status,
                            normalized_brief, plan_json, plan_hash, validation_json,
                            created_at, updated_at
                        ) VALUES (
                            :id, :project_id, :environment_id, :version, :status,
                            CAST(:specification AS jsonb), CAST(:plan AS jsonb),
                            :content_hash, CAST(:validation AS jsonb), :created_at, :updated_at
                        )
                        """
                    ),
                    {
                        "id": plan_id,
                        "project_id": "p-legacy",
                        "environment_id": "e-legacy",
                        "version": 7,
                        "status": "NEEDS_INPUT",
                        "specification": json.dumps(specification),
                        "plan": json.dumps(plan),
                        "content_hash": content_hash,
                        "validation": json.dumps(validation),
                        "created_at": created_at,
                        "updated_at": updated_at,
                    },
                )
    finally:
        await runtime.dispose()


async def _verify_legacy_migration(database_url: str, owner: str, plan_id):
    settings = Settings(_env_file=None, database_url=database_url)
    runtime = create_database_runtime(settings.database_url)
    try:
        async with runtime.session_factory() as session:
            async with session.begin():
                result = await get_plan(session, plan_id, _principal(owner))
                assert result is not None
                identity, version = result
                assert identity.owner_subject == LEGACY_OWNER_SUBJECT
                assert identity.current_version == 7
                assert version.version == 7
                assert version.legacy_project_id == "p-legacy"
                assert version.legacy_environment_id == "e-legacy"
                assert version.legacy_status == "NEEDS_INPUT"
                assert version.provenance_json == []
                assert version.hash_format_version == 0
                assert version.legacy_updated_at.year == 2026
                changed_principal = await get_plan(
                    session, plan_id, _principal("principal-changed-after-migration"),
                )
                assert changed_principal is not None
    finally:
        await runtime.dispose()


def _planning_snapshot(name: str) -> ExperimentPlanResponse:
    specification = ExperimentSpecification(
        name=name,
        project="project-id",
        environment="environment-id",
        hypothesis="A reviewed proposal",
    )
    plan = ExperimentPlan(summary="Persisted non-executing plan", specification=specification)
    validation = ValidationReport(
        overall_status=PlanReadiness.NEEDS_INPUT,
        summary="Readiness remains incomplete",
        specification=specification,
        external_prerequisites=[
            ExternalPrerequisite(
                name="project",
                status=ReadinessStatus.AVAILABLE,
                source="flagsmith",
                message="Verified project response.",
                evidence="project-id",
                independently_verified=True,
            )
        ],
    )
    return ExperimentPlanResponse(plan=plan, validation=validation)


async def _verify_postgresql_plan_persistence(database_url: str):
    settings = Settings(_env_file=None, database_url=database_url)
    runtime = create_database_runtime(settings.database_url)
    owner = f"integration-owner-{uuid4()}"
    provenance = [
        FieldProvenance(
            field_path="name",
            source=ProvenanceSource.USER_CONFIRMED,
            explanation="Confirmed by the test operator.",
        ),
        FieldProvenance(
            field_path="hypothesis",
            source=ProvenanceSource.AI_INFERRED,
            explanation="Suggestion awaits confirmation.",
        ),
        FieldProvenance(
            field_path="project",
            source=ProvenanceSource.USER_PROVIDED,
            explanation="Supplied in the original brief.",
        ),
        FieldProvenance(
            field_path="feature_key",
            source=ProvenanceSource.UNKNOWN,
            explanation="No value was supplied.",
        ),
    ]
    first_snapshot = _planning_snapshot("version one")
    draft = ExperimentDraftResponse(
        specification=first_snapshot.plan.specification,
        provenance=provenance,
        missing_information=[],
        clarification_questions=[],
        suggested_values=[],
        conflicts=[],
        ambiguities=[],
        planning=first_snapshot,
        generation=GenerationMetadata(provider="mock", model="mock", duration_ms=0),
    )
    try:
        async with transaction_scope(runtime.session_factory) as session:
            identity, first = await create_plan(
                session, _principal(owner), first_snapshot, provenance, draft,
            )

        async with runtime.session_factory() as session:
            async with session.begin():
                current = await get_plan(session, identity.id, _principal(owner))
                assert current is not None
                assert current[1].version == 1
                assert current[1].provenance_json == [p.model_dump(mode="json") for p in provenance]
                assert current[1].draft_json == draft.model_dump(mode="json")
                assert current[1].validation_json["external_prerequisites"][0]["evidence"] == "project-id"
                assert current[1].content_hash == first.content_hash
                assert await get_plan(
                    session, identity.id, _principal("different-principal"),
                ) is None
                assert await get_plan_version(
                    session, identity.id, 1, _principal(owner),
                ) is not None

        mutation_attempts = (
            (
                "UPDATE experiment_plan_versions SET content_hash = :value WHERE plan_id = :plan_id AND version = 1",
                {"value": "tampered", "plan_id": str(identity.id)},
            ),
            (
                "DELETE FROM experiment_plan_versions WHERE plan_id = :plan_id AND version = 1",
                {"plan_id": str(identity.id)},
            ),
        )
        for statement, parameters in mutation_attempts:
            with pytest.raises(DBAPIError):
                async with runtime.session_factory() as session:
                    async with session.begin():
                        await session.execute(text(statement), parameters)

        async with transaction_scope(runtime.session_factory) as session:
            second = await append_plan_version(
                session, identity.id, _principal(owner),
                _planning_snapshot("version two"), provenance,
            )
            assert second is not None and second[1].version == 2
        async with runtime.session_factory() as session:
            async with session.begin():
                old_version = await get_plan_version(
                    session, identity.id, 1, _principal(owner),
                )
                current = await get_plan(session, identity.id, _principal(owner))
                assert old_version is not None and old_version[1].content_hash == first.content_hash
                assert current is not None and current[1].version == 2

        async def append_concurrently(name: str) -> int:
            async with transaction_scope(runtime.session_factory) as session:
                result = await append_plan_version(
                    session, identity.id, _principal(owner),
                    _planning_snapshot(name), provenance,
                )
                assert result is not None
                return result[1].version

        allocated = await asyncio.gather(
            append_concurrently("concurrent-a"),
            append_concurrently("concurrent-b"),
        )
        assert sorted(allocated) == [3, 4]
        async with runtime.session_factory() as session:
            async with session.begin():
                current = await get_plan(session, identity.id, _principal(owner))
                assert current is not None and current[1].version == 4

        rolled_back_id = None
        with pytest.raises(RuntimeError):
            async with transaction_scope(runtime.session_factory) as session:
                rolled_back, _ = await create_plan(
                    session, _principal(owner),
                    _planning_snapshot("rolled back"), provenance,
                )
                rolled_back_id = rolled_back.id
                raise RuntimeError("test rollback")
        async with runtime.session_factory() as session:
            async with session.begin():
                assert await get_plan(
                    session, rolled_back_id, _principal(owner),
                ) is None

        await _verify_draft_api_round_trip(runtime, database_url, owner)
        await _verify_corruption_detection(runtime, owner)
        await _verify_postgresql_decisions(runtime, owner)
    finally:
        await runtime.dispose()


async def _verify_corruption_detection(runtime, owner: str):
    async with transaction_scope(runtime.session_factory) as session:
        identity, _ = await create_plan(
            session, _principal(owner), _planning_snapshot("tamper detection"),
        )
    for sql in (
        """
        UPDATE experiment_plan_versions
        SET plan_json = jsonb_set(plan_json, '{summary}', '"tampered"'::jsonb)
        WHERE plan_id = :plan_id AND version = 1
        """,
        """
        UPDATE experiment_plan_versions
        SET hash_format_version = 999
        WHERE plan_id = :plan_id AND version = 1
        """,
    ):
        async with runtime.session_factory() as session:
            async with session.begin():
                await session.execute(text("ALTER TABLE experiment_plan_versions DISABLE TRIGGER experiment_plan_versions_immutable"))
                try:
                    await session.execute(text(sql), {"plan_id": identity.id})
                finally:
                    await session.execute(text("ALTER TABLE experiment_plan_versions ENABLE TRIGGER experiment_plan_versions_immutable"))
        with pytest.raises(PlanIntegrityError):
            async with runtime.session_factory() as session:
                async with session.begin():
                    await get_plan(session, identity.id, _principal(owner))
        with pytest.raises(PlanIntegrityError):
            async with runtime.session_factory() as session:
                async with session.begin():
                    await list_plans(
                        session, _principal(owner), offset=0, limit=20,
                    )


async def _verify_postgresql_decisions(runtime, owner: str):
    principal = _principal(owner)
    async with transaction_scope(runtime.session_factory) as session:
        identity, version = await create_plan(
            session,
            principal,
            _planning_snapshot("decision persistence"),
        )

    async with runtime.session_factory() as session:
        async with session.begin():
            assert await get_owned_plan_version(
                session, identity.id, 1, principal,
            ) is not None
            foreign = _principal(f"{owner}-foreign")
            assert await get_owned_plan_version(
                session, identity.id, 1, foreign,
            ) is None
            assert await get_plan_decisions(
                session, identity.id, foreign, offset=0, limit=20,
            ) is None
            assert await get_plan_decision(
                session, identity.id, uuid4(), foreign,
            ) is None

    async with transaction_scope(runtime.session_factory) as session:
        assert await append_plan_version(
            session,
            identity.id,
            _principal(f"{owner}-foreign"),
            _planning_snapshot("foreign append"),
        ) is None

    rejection = rejection_revalidation_snapshot(
        identity.id,
        version.version,
        version.content_hash,
    )
    saved, was_idempotent = await record_plan_decision(
        runtime.session_factory,
        principal=principal,
        plan_id=identity.id,
        plan_version=version.version,
        content_hash=version.content_hash,
        decision_type=DecisionType.REJECTED,
        idempotency_key="pg-rejection-1",
        revalidation=rejection,
        rejection_reason="Evidence is incomplete.",
    )
    assert not was_idempotent
    replay, was_idempotent = await record_plan_decision(
        runtime.session_factory,
        principal=principal,
        plan_id=identity.id,
        plan_version=version.version,
        content_hash=version.content_hash,
        decision_type=DecisionType.REJECTED,
        idempotency_key="pg-rejection-1",
        revalidation=rejection,
        rejection_reason="Evidence is incomplete.",
    )
    assert was_idempotent and replay.id == saved.id
    async with runtime.session_factory() as session:
        async with session.begin():
            own_history = await get_plan_decisions(
                session, identity.id, principal, offset=0, limit=20,
            )
            assert own_history is not None
            assert len(own_history[0]) == own_history[1] == 1
            assert own_history[0][0].audit.idempotency_reference
            assert (await get_plan_decision(
                session, identity.id, saved.id, principal,
            )).id == saved.id
            assert await get_idempotent_decision(
                session,
                principal,
                "pg-rejection-1",
                saved.audit.metadata["request_hash"],
            ) is not None
            with pytest.raises(DecisionIdempotencyConflictError):
                await get_idempotent_decision(
                    session,
                    principal,
                    "pg-rejection-1",
                    "0" * 64,
                )

    with pytest.raises(DecisionConflictError):
        await record_plan_decision(
            runtime.session_factory,
            principal=principal,
            plan_id=identity.id,
            plan_version=version.version,
            content_hash=version.content_hash,
            decision_type=DecisionType.REJECTED,
            idempotency_key="pg-rejection-2",
            revalidation=rejection,
            rejection_reason="Different reason.",
        )

    async with transaction_scope(runtime.session_factory) as session:
        concurrent_identity, concurrent_version = await create_plan(
            session,
            principal,
            _planning_snapshot("concurrent decision"),
        )
    concurrent_revalidation = rejection_revalidation_snapshot(
        concurrent_identity.id,
        concurrent_version.version,
        concurrent_version.content_hash,
    )

    async def submit_same_decision():
        return await record_plan_decision(
            runtime.session_factory,
            principal=principal,
            plan_id=concurrent_identity.id,
            plan_version=concurrent_version.version,
            content_hash=concurrent_version.content_hash,
            decision_type=DecisionType.REJECTED,
            idempotency_key="pg-concurrent-idempotency",
            revalidation=concurrent_revalidation,
            rejection_reason="Concurrent retry.",
        )

    concurrent_results = await asyncio.gather(
        submit_same_decision(),
        submit_same_decision(),
    )
    assert len({result[0].id for result in concurrent_results}) == 1
    assert sorted(result[1] for result in concurrent_results) == [False, True]

    approval_specification = ExperimentSpecification.model_validate({
        "name": "PostgreSQL approval test",
        "description": "A fully specified test-only plan.",
        "hypothesis": "A stable variant improves purchases.",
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
            "sdk_evidence": "Integration test fixture",
            "exposure_identity_strategy": "stable_user_id",
            "conversion_identity_strategy": "stable_user_id",
            "exposure_event_requirement": "Emit assignment exposure",
            "conversion_event_name": "purchase_completed",
        },
    })
    approval_prerequisites = PrerequisiteSnapshot(
        project_status=ReadinessStatus.AVAILABLE,
        project_message="Test-only verified project.",
        project=ResolvedProject(id="project-id", name="Test project"),
        environment_status=ReadinessStatus.AVAILABLE,
        environment_message="Test-only verified environment.",
        environment=ResolvedEnvironment(
            id="environment-id",
            name="Test environment",
            project_id="project-id",
        ),
        feature_status=ReadinessStatus.AVAILABLE,
        feature_message="Test-only verified feature.",
        feature=ResolvedFeature(
            id="feature-id",
            name="checkout_simplified",
            feature_type="MULTIVARIATE",
            multivariate_options=[
                ResolvedVariantOption(
                    id="option-control",
                    key="control",
                    value_type="boolean",
                    value=False,
                ),
                ResolvedVariantOption(
                    id="option-simplified",
                    key="simplified",
                    value_type="boolean",
                    value=True,
                ),
            ],
        ),
        feature_experiment_status=ReadinessStatus.AVAILABLE,
        feature_experiment_message="Test-only keyed options.",
        warehouse_status=ReadinessStatus.AVAILABLE,
        warehouse_message="Test-only verified warehouse fixture.",
        warehouse_evidence="Test-only warehouse evidence.",
    )
    approval_report = validate_experiment(
        approval_specification,
        approval_prerequisites,
    )
    assert approval_report.overall_status == PlanReadiness.READY_FOR_REVIEW
    approval_plan = ExperimentPlanResponse(
        plan=ExperimentPlan(
            summary="Persisted test-only approval proposal.",
            specification=approval_specification,
        ),
        validation=approval_report,
    )
    async with transaction_scope(runtime.session_factory) as session:
        approval_identity, approval_version = await create_plan(
            session,
            principal,
            approval_plan,
        )
    approval_revalidation = build_revalidation_snapshot(
        approval_identity.id,
        approval_version.version,
        approval_version.content_hash,
        approval_report,
    )
    assert approval_revalidation.outcome.value == "PASSED"
    approved, was_idempotent = await record_plan_decision(
        runtime.session_factory,
        principal=principal,
        plan_id=approval_identity.id,
        plan_version=approval_version.version,
        content_hash=approval_version.content_hash,
        decision_type=DecisionType.APPROVED,
        idempotency_key="pg-approval-1",
        revalidation=approval_revalidation,
    )
    assert not was_idempotent
    async with runtime.session_factory() as session:
        async with session.begin():
            approval_history = await get_plan_decisions(
                session,
                approval_identity.id,
                principal,
                offset=0,
                limit=20,
            )
            assert approval_history is not None
            assert approval_history[0][0].id == approved.id
            assert approval_history[0][0].revalidation.outcome.value == "PASSED"

    immutable_attempts = (
        (
            "UPDATE experiment_plan_decisions SET rejection_reason = 'mutated' WHERE id = :id",
            {"id": saved.id},
        ),
        (
            "DELETE FROM experiment_plan_decisions WHERE id = :id",
            {"id": saved.id},
        ),
        (
            "UPDATE experiment_plan_decision_audit SET actor_subject = 'mutated' WHERE decision_id = :id",
            {"id": saved.id},
        ),
        (
            "DELETE FROM experiment_plan_decision_audit WHERE decision_id = :id",
            {"id": saved.id},
        ),
    )
    for statement, parameters in immutable_attempts:
        with pytest.raises(DBAPIError):
            async with runtime.session_factory() as session:
                async with session.begin():
                    await session.execute(text(statement), parameters)

    async with runtime.engine.begin() as connection:
        await connection.execute(text(
            "ALTER TABLE experiment_plan_decision_audit "
            "DISABLE TRIGGER experiment_plan_decision_audit_immutable"
        ))
        await connection.execute(
            text(
                """
                UPDATE experiment_plan_decision_audit
                SET metadata_json = jsonb_set(metadata_json, '{schema_version}', '2'::jsonb)
                WHERE decision_id = :decision_id
                """
            ),
            {"decision_id": saved.id},
        )
        await connection.execute(text(
            "ALTER TABLE experiment_plan_decision_audit "
            "ENABLE TRIGGER experiment_plan_decision_audit_immutable"
        ))
    with pytest.raises(PlanIntegrityError):
        async with runtime.session_factory() as session:
            async with session.begin():
                await get_plan_decision(
                    session,
                    identity.id,
                    saved.id,
                    principal,
                )

    async with runtime.engine.begin() as connection:
        await connection.execute(text(
            "ALTER TABLE experiment_plan_decision_audit "
            "DISABLE TRIGGER experiment_plan_decision_audit_immutable"
        ))
        await connection.execute(
            text(
                "DELETE FROM experiment_plan_decision_audit "
                "WHERE decision_id = :decision_id"
            ),
            {"decision_id": saved.id},
        )
        await connection.execute(text(
            "ALTER TABLE experiment_plan_decision_audit "
            "ENABLE TRIGGER experiment_plan_decision_audit_immutable"
        ))
    with pytest.raises(PlanIntegrityError):
        async with runtime.session_factory() as session:
            async with session.begin():
                await get_plan_decision(
                    session,
                    identity.id,
                    saved.id,
                    principal,
                )

    rollback_identity = None
    async with transaction_scope(runtime.session_factory) as session:
        rollback_identity, rollback_version = await create_plan(
            session,
            principal,
            _planning_snapshot("audit rollback"),
        )
    rollback_revalidation = rejection_revalidation_snapshot(
        rollback_identity.id,
        rollback_version.version,
        rollback_version.content_hash,
    )
    suffix = uuid4().hex
    function_name = f"test_fail_plan_decision_audit_{suffix}"
    trigger_name = f"test_fail_plan_decision_audit_{suffix}"
    async with runtime.engine.begin() as connection:
        await connection.execute(text(
            f"""
            CREATE FUNCTION {function_name}()
            RETURNS trigger
            LANGUAGE plpgsql
            AS $$
            BEGIN
                RAISE EXCEPTION 'injected audit failure';
            END;
            $$;
            """
        ))
        await connection.execute(text(
            f"""
            CREATE TRIGGER {trigger_name}
            BEFORE INSERT ON experiment_plan_decision_audit
            FOR EACH ROW EXECUTE FUNCTION {function_name}();
            """
        ))
    try:
        with pytest.raises(DBAPIError):
            await record_plan_decision(
                runtime.session_factory,
                principal=principal,
                plan_id=rollback_identity.id,
                plan_version=rollback_version.version,
                content_hash=rollback_version.content_hash,
                decision_type=DecisionType.REJECTED,
                idempotency_key="pg-audit-failure",
                revalidation=rollback_revalidation,
                rejection_reason="The audit insert must fail.",
            )
    finally:
        async with runtime.engine.begin() as connection:
            await connection.execute(text(
                f"DROP TRIGGER {trigger_name} ON experiment_plan_decision_audit"
            ))
            await connection.execute(text(f"DROP FUNCTION {function_name}()"))
    async with runtime.session_factory() as session:
        async with session.begin():
            decision_count = await session.scalar(
                text("SELECT count(*) FROM experiment_plan_decisions WHERE plan_id = :id"),
                {"id": rollback_identity.id},
            )
            audit_count = await session.scalar(
                text("SELECT count(*) FROM experiment_plan_decision_audit WHERE plan_id = :id"),
                {"id": rollback_identity.id},
            )
            assert decision_count == audit_count == 0


async def _verify_draft_api_round_trip(runtime, database_url: str, owner: str):
    from app.main import create_app

    class MockProvider:
        provider_name = "mock"
        model_name = "mock-gemini"

        async def generate(self, *, instructions, input_text, schema):
            return StructuredGeneration(
                output_json=json.dumps({
                    "specification": {"name": "Server-side proposal"},
                    "ambiguities": [],
                }),
                model=self.model_name,
                usage=GenerationUsage(input_tokens=2, output_tokens=3),
            )

    class ReadOnlyAdapter:
        client = type("Client", (), {"close": staticmethod(lambda: None)})()

        async def list_projects(self):
            raise AssertionError("This draft has no project selection.")

    settings = Settings(
        _env_file=None,
        database_url=database_url,
        local_owner_subject=owner,
    )
    app = create_app(settings, adapter=ReadOnlyAdapter())
    app.state.database_runtime = runtime
    app.dependency_overrides[get_structured_output_provider] = MockProvider
    app.dependency_overrides[get_flagsmith_adapter] = lambda: app.state.flagsmith_adapter
    prompt_marker = "PRIVATE_PROMPT_MUST_NOT_BE_STORED"
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://experimentops.test",
    ) as client:
        saved = await client.post(
            "/api/v1/experiments/drafts",
            json={
                "request": prompt_marker,
                "provided_specification": {"description": "Provided description"},
                "confirmed_specification": {"hypothesis": "Confirmed hypothesis"},
            },
        )
        assert saved.status_code == 201
        body = saved.json()
        persisted_provenance = [
            FieldProvenance.model_validate(item)
            for item in body["provenance"]
        ]
        async with runtime.session_factory() as session:
            async with session.begin():
                persisted = await get_plan(
                    session, UUID(body["id"]), _principal(owner),
                )
                assert persisted is not None
                assert persisted[0].owner_subject == owner
        assert body["draft"] is not None
        assert {item["source"] for item in body["provenance"]} >= {
            "AI_INFERRED", "USER_CONFIRMED", "USER_PROVIDED", "UNKNOWN",
        }
        source_by_path = {
            item["field_path"]: item["source"] for item in body["provenance"]
        }
        assert source_by_path["name"] == "AI_INFERRED"
        assert source_by_path["hypothesis"] == "USER_CONFIRMED"
        assert source_by_path["description"] == "USER_PROVIDED"
        assert source_by_path["instrumentation.sdk_readiness"] == "UNKNOWN"
        assert body["draft"]["specification"]["instrumentation"]["sdk_readiness"] == "unknown"
        assert all(
            item["status"] != "available"
            for item in body["validation"]["external_prerequisites"]
        )
        assert prompt_marker not in saved.text

        retrieved = await client.get(
            f"/api/v1/experiments/plans/{body['id']}/versions/{body['version']}",
        )
        assert retrieved.status_code == 200
        assert retrieved.json()["draft"] == body["draft"]
        assert retrieved.json()["provenance"] == body["provenance"]
        assert retrieved.json()["integrity_status"] == "verified"
        assert retrieved.json()["summary"]["provenance"]["ai_inferred"] >= 1

        async with transaction_scope(runtime.session_factory) as session:
            await append_plan_version(
                session,
                UUID(body["id"]),
                _principal(owner),
                _planning_snapshot("Persisted review version two"),
                persisted_provenance,
            )
            await create_plan(
                session,
                _principal(owner),
                _planning_snapshot("Another listed plan"),
                persisted_provenance,
            )
            foreign_identity, _ = await create_plan(
                session, _principal(f"{owner}-foreign"),
                _planning_snapshot("Foreign plan"),
            )

        history = await client.get(
            f"/api/v1/experiments/plans/{body['id']}/versions",
        )
        assert history.status_code == 200
        assert [item["version"] for item in history.json()["items"]] == [2, 1]
        assert all(
            item["integrity_status"] == "verified"
            for item in history.json()["items"]
        )
        current = await client.get(f"/api/v1/experiments/plans/{body['id']}")
        assert current.status_code == 200
        assert current.json()["version"] == 2
        assert current.json()["is_current"] is True
        assert current.json()["summary"]["readiness"] == "NEEDS_INPUT"
        assert current.json()["summary"]["provenance"]["unknown"] >= 1
        assert prompt_marker not in current.text

        first_page = await client.get("/api/v1/experiments/plans?page=1&page_size=1")
        first_page_repeat = await client.get(
            "/api/v1/experiments/plans?page=1&page_size=1",
        )
        pages = [
            await client.get(
                f"/api/v1/experiments/plans?page={page}&page_size=1",
            )
            for page in range(1, 5)
        ]
        assert first_page.status_code == first_page_repeat.status_code == 200
        assert all(page.status_code == 200 for page in pages)
        assert first_page.json()["total"] == 4
        first_id = first_page.json()["items"][0]["id"]
        assert first_id == first_page_repeat.json()["items"][0]["id"]
        listed_ids = [
            page.json()["items"][0]["id"]
            for page in pages
        ]
        assert len(set(listed_ids)) == 4
        assert str(foreign_identity.id) not in listed_ids
        assert all(
            "plan" not in item and "validation" not in item
            for page in pages
            for item in page.json()["items"]
        )
        assert (await client.get(
            "/api/v1/experiments/plans?owner_subject=another-principal",
        )).status_code == 422
        assert (await client.get(
            f"/api/v1/experiments/plans/{uuid4()}",
        )).json() == {"detail": "Experiment plan was not found."}
        assert (
            await client.get(
                f"/api/v1/experiments/plans/{foreign_identity.id}/versions",
            )
        ).status_code == 404
        assert (
            await client.get(
                f"/api/v1/experiments/plans/{foreign_identity.id}/versions/1",
            )
        ).status_code == 404
        async with transaction_scope(runtime.session_factory) as session:
            assert await append_plan_version(
                session,
                foreign_identity.id,
                _principal(owner),
                _planning_snapshot("Unauthorized version attempt"),
                persisted_provenance,
            ) is None

        settings.local_owner_subject = "different-configured-principal"
        hidden = await client.get(f"/api/v1/experiments/plans/{body['id']}")
        assert hidden.status_code == 404
        assert hidden.json() == {
            "detail": "Experiment plan was not found.",
        }

        async with runtime.session_factory() as session:
            async with session.begin():
                await session.execute(text(
                    "ALTER TABLE experiment_plan_versions "
                    "DISABLE TRIGGER experiment_plan_versions_immutable"
                ))
                try:
                    await session.execute(
                        text(
                            """
                            UPDATE experiment_plan_versions
                            SET plan_json = jsonb_set(plan_json, '{summary}', '"tampered"'::jsonb)
                            WHERE plan_id = :plan_id AND version = 2
                            """
                        ),
                        {"plan_id": body["id"]},
                    )
                finally:
                    await session.execute(text(
                        "ALTER TABLE experiment_plan_versions "
                        "ENABLE TRIGGER experiment_plan_versions_immutable"
                    ))
        settings.local_owner_subject = owner
        corrupted_review = await client.get(
            f"/api/v1/experiments/plans/{body['id']}",
        )
        assert corrupted_review.status_code == 500
        assert corrupted_review.json()["error"]["code"] == "PLAN_INTEGRITY_FAILED"


def _build_approvable_plan_and_report(name: str) -> tuple[ExperimentPlanResponse, ValidationReport]:
    specification = ExperimentSpecification.model_validate({
        "name": name,
        "description": "A fully specified test-only plan.",
        "hypothesis": "A stable variant improves purchases.",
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
            "sdk_evidence": "Integration test fixture",
            "exposure_identity_strategy": "stable_user_id",
            "conversion_identity_strategy": "stable_user_id",
            "exposure_event_requirement": "Emit assignment exposure",
            "conversion_event_name": "purchase_completed",
        },
    })
    prerequisites = PrerequisiteSnapshot(
        project_status=ReadinessStatus.AVAILABLE,
        project_message="Test-only verified project.",
        project=ResolvedProject(id="project-id", name="Test project"),
        environment_status=ReadinessStatus.AVAILABLE,
        environment_message="Test-only verified environment.",
        environment=ResolvedEnvironment(
            id="environment-id",
            name="Test environment",
            project_id="project-id",
        ),
        feature_status=ReadinessStatus.AVAILABLE,
        feature_message="Test-only verified feature.",
        feature=ResolvedFeature(
            id="feature-id",
            name="checkout_simplified",
            feature_type="MULTIVARIATE",
            multivariate_options=[
                ResolvedVariantOption(
                    id="option-control",
                    key="control",
                    value_type="boolean",
                    value=False,
                ),
                ResolvedVariantOption(
                    id="option-simplified",
                    key="simplified",
                    value_type="boolean",
                    value=True,
                ),
            ],
        ),
        feature_experiment_status=ReadinessStatus.AVAILABLE,
        feature_experiment_message="Test-only keyed options.",
        warehouse_status=ReadinessStatus.AVAILABLE,
        warehouse_message="Test-only verified warehouse fixture.",
        warehouse_evidence="Test-only warehouse evidence.",
    )
    report = validate_experiment(specification, prerequisites)
    assert report.overall_status == PlanReadiness.READY_FOR_REVIEW
    plan_response = ExperimentPlanResponse(
        plan=ExperimentPlan(
            summary="Persisted test-only approvable proposal.",
            specification=specification,
        ),
        validation=report,
    )
    return plan_response, report


def test_postgresql_concurrent_approved_vs_rejected_decision_race():
    database_url = _verified_test_database_url()
    run_with_database_event_loop(
        _verify_concurrent_approved_vs_rejected_decision_race(database_url)
    )


async def _verify_concurrent_approved_vs_rejected_decision_race(database_url: str):
    settings = Settings(_env_file=None, database_url=database_url)
    runtime = create_database_runtime(settings.database_url)
    principal = _principal(f"integration-race-owner-{uuid4()}")
    try:
        plan_response, report = _build_approvable_plan_and_report(
            f"PostgreSQL concurrent race {uuid4().hex}",
        )
        async with transaction_scope(runtime.session_factory) as session:
            identity, version = await create_plan(session, principal, plan_response)

        approval_revalidation = build_revalidation_snapshot(
            identity.id,
            version.version,
            version.content_hash,
            report,
        )
        assert approval_revalidation.outcome.value == "PASSED"
        rejection_revalidation = rejection_revalidation_snapshot(
            identity.id,
            version.version,
            version.content_hash,
        )

        # Synchronize both tasks right before invoking record_plan_decision so
        # both independent transactions contend on the plan row lock.
        barrier = asyncio.Barrier(2)

        async def submit_approve():
            await asyncio.wait_for(barrier.wait(), timeout=5.0)
            try:
                saved, was_idempotent = await record_plan_decision(
                    runtime.session_factory,
                    principal=principal,
                    plan_id=identity.id,
                    plan_version=version.version,
                    content_hash=version.content_hash,
                    decision_type=DecisionType.APPROVED,
                    idempotency_key=f"pg-race-approve-{uuid4().hex}",
                    revalidation=approval_revalidation,
                )
                return ("winner", saved, was_idempotent)
            except DecisionConflictError as exc:
                return ("conflict", DecisionType.APPROVED, exc)

        async def submit_reject():
            await asyncio.wait_for(barrier.wait(), timeout=5.0)
            try:
                saved, was_idempotent = await record_plan_decision(
                    runtime.session_factory,
                    principal=principal,
                    plan_id=identity.id,
                    plan_version=version.version,
                    content_hash=version.content_hash,
                    decision_type=DecisionType.REJECTED,
                    idempotency_key=f"pg-race-reject-{uuid4().hex}",
                    revalidation=rejection_revalidation,
                    rejection_reason="Competing concurrent rejection.",
                )
                return ("winner", saved, was_idempotent)
            except DecisionConflictError as exc:
                return ("conflict", DecisionType.REJECTED, exc)

        results = await asyncio.wait_for(
            asyncio.gather(submit_approve(), submit_reject()),
            timeout=15.0,
        )
        winners = [item for item in results if item[0] == "winner"]
        conflicts = [item for item in results if item[0] == "conflict"]
        assert len(winners) == 1
        assert len(conflicts) == 1
        _, winning_decision, was_idempotent = winners[0]
        assert was_idempotent is False
        assert winning_decision.decision_type in {
            DecisionType.APPROVED,
            DecisionType.REJECTED,
        }
        assert conflicts[0][1] != winning_decision.decision_type

        async with runtime.session_factory() as session:
            async with session.begin():
                decision_count = await session.scalar(
                    text("SELECT count(*) FROM experiment_plan_decisions WHERE plan_id = :id"),
                    {"id": identity.id},
                )
                audit_count = await session.scalar(
                    text("SELECT count(*) FROM experiment_plan_decision_audit WHERE plan_id = :id"),
                    {"id": identity.id},
                )
                assert decision_count == 1
                assert audit_count == 1
                history = await get_plan_decisions(
                    session,
                    identity.id,
                    principal,
                    offset=0,
                    limit=20,
                )
                assert history is not None
                items, total = history
                assert total == 1 and len(items) == 1
                assert items[0].id == winning_decision.id
                assert items[0].decision_type == winning_decision.decision_type
                assert items[0].audit.id == winning_decision.audit.id
                assert items[0].audit.audit_hash == winning_decision.audit.audit_hash
    finally:
        await runtime.dispose()


def test_postgresql_approved_rollback_after_audit_write_failure():
    database_url = _verified_test_database_url()
    run_with_database_event_loop(
        _verify_approved_rollback_after_audit_write_failure(database_url)
    )


async def _verify_approved_rollback_after_audit_write_failure(database_url: str):
    settings = Settings(_env_file=None, database_url=database_url)
    runtime = create_database_runtime(settings.database_url)
    principal = _principal(f"integration-approval-rollback-{uuid4()}")
    suffix = uuid4().hex
    function_name = f"test_fail_approved_audit_{suffix}"
    trigger_name = f"test_fail_approved_audit_{suffix}"
    try:
        plan_response, report = _build_approvable_plan_and_report(
            f"PostgreSQL approval audit rollback {suffix}",
        )
        async with transaction_scope(runtime.session_factory) as session:
            identity, version = await create_plan(session, principal, plan_response)

        approval_revalidation = build_revalidation_snapshot(
            identity.id,
            version.version,
            version.content_hash,
            report,
        )
        assert approval_revalidation.outcome.value == "PASSED"

        async with runtime.engine.begin() as connection:
            await connection.execute(text(
                f"""
                CREATE FUNCTION {function_name}()
                RETURNS trigger
                LANGUAGE plpgsql
                AS $$
                BEGIN
                    RAISE EXCEPTION 'injected approved audit failure';
                END;
                $$;
                """
            ))
            await connection.execute(text(
                f"""
                CREATE TRIGGER {trigger_name}
                BEFORE INSERT ON experiment_plan_decision_audit
                FOR EACH ROW EXECUTE FUNCTION {function_name}();
                """
            ))
        try:
            with pytest.raises(DBAPIError):
                await record_plan_decision(
                    runtime.session_factory,
                    principal=principal,
                    plan_id=identity.id,
                    plan_version=version.version,
                    content_hash=version.content_hash,
                    decision_type=DecisionType.APPROVED,
                    idempotency_key=f"pg-approved-audit-fail-{suffix}",
                    revalidation=approval_revalidation,
                )
        finally:
            async with runtime.engine.begin() as connection:
                await connection.execute(text(
                    f"DROP TRIGGER IF EXISTS {trigger_name} ON experiment_plan_decision_audit"
                ))
                await connection.execute(text(f"DROP FUNCTION IF EXISTS {function_name}()"))

        async with runtime.session_factory() as session:
            async with session.begin():
                decision_count = await session.scalar(
                    text("SELECT count(*) FROM experiment_plan_decisions WHERE plan_id = :id"),
                    {"id": identity.id},
                )
                audit_count = await session.scalar(
                    text("SELECT count(*) FROM experiment_plan_decision_audit WHERE plan_id = :id"),
                    {"id": identity.id},
                )
                assert decision_count == 0
                assert audit_count == 0

        # Confirm the database remains usable after rollback and trigger cleanup.
        saved, was_idempotent = await record_plan_decision(
            runtime.session_factory,
            principal=principal,
            plan_id=identity.id,
            plan_version=version.version,
            content_hash=version.content_hash,
            decision_type=DecisionType.APPROVED,
            idempotency_key=f"pg-approved-after-cleanup-{suffix}",
            revalidation=approval_revalidation,
        )
        assert was_idempotent is False
        assert saved.decision_type == DecisionType.APPROVED
        async with runtime.session_factory() as session:
            async with session.begin():
                decision_count = await session.scalar(
                    text("SELECT count(*) FROM experiment_plan_decisions WHERE plan_id = :id"),
                    {"id": identity.id},
                )
                audit_count = await session.scalar(
                    text("SELECT count(*) FROM experiment_plan_decision_audit WHERE plan_id = :id"),
                    {"id": identity.id},
                )
                assert decision_count == 1
                assert audit_count == 1
    finally:
        await runtime.dispose()


def test_postgresql_execution_persistence_triggers_and_concurrency(monkeypatch):
    database_url = _verified_test_database_url()
    monkeypatch.setenv("DATABASE_URL", database_url)
    get_settings.cache_clear()
    backend_root = Path(__file__).resolve().parents[2]
    migration_config = Config(str(backend_root / "alembic.ini"))
    migration_config.set_main_option("script_location", str(backend_root / "migrations"))
    try:
        command.upgrade(migration_config, "head")
        run_with_database_event_loop(
            _verify_postgresql_execution_persistence(database_url),
        )
    finally:
        get_settings.cache_clear()


async def _verify_postgresql_execution_persistence(database_url: str):
    settings = Settings(_env_file=None, database_url=database_url)
    runtime = create_database_runtime(settings.database_url)
    principal = _principal(f"integration-exec-owner-{uuid4()}")
    try:
        # 1. Create and approve plan version
        plan_response, report = _build_approvable_plan_and_report(
            f"PostgreSQL execution persistence {uuid4().hex}",
        )
        async with transaction_scope(runtime.session_factory) as session:
            identity, version = await create_plan(session, principal, plan_response)
        approval_revalidation = build_revalidation_snapshot(
            identity.id, version.version, version.content_hash, report,
        )
        approved, _ = await record_plan_decision(
            runtime.session_factory,
            principal=principal,
            plan_id=identity.id,
            plan_version=version.version,
            content_hash=version.content_hash,
            decision_type=DecisionType.APPROVED,
            idempotency_key=f"pg-exec-approve-{uuid4().hex}",
            revalidation=approval_revalidation,
        )

        # 2. Verify BEFORE INSERT trigger rejects REJECTED decision & mismatched hash
        rej_plan, _ = _build_approvable_plan_and_report(f"Rejected exec {uuid4().hex}")
        async with transaction_scope(runtime.session_factory) as session:
            rej_id, rej_ver = await create_plan(session, principal, rej_plan)
        rejected, _ = await record_plan_decision(
            runtime.session_factory,
            principal=principal,
            plan_id=rej_id.id,
            plan_version=rej_ver.version,
            content_hash=rej_ver.content_hash,
            decision_type=DecisionType.REJECTED,
            idempotency_key=f"pg-exec-reject-{uuid4().hex}",
            revalidation=rejection_revalidation_snapshot(
                rej_id.id, rej_ver.version, rej_ver.content_hash,
            ),
            rejection_reason="Rejected before execution.",
        )
        with pytest.raises(DBAPIError):
            async with runtime.session_factory() as session:
                async with session.begin():
                    await session.execute(
                        text(
                            """
                            INSERT INTO experiment_plan_executions (
                                id, plan_id, plan_version, decision_id, content_hash,
                                principal_subject, idempotency_key, request_hash,
                                status, step_results_json, created_at
                            ) VALUES (
                                :id, :plan_id, :plan_version, :decision_id, :content_hash,
                                :principal, :idempotency_key, :request_hash,
                                'PENDING', '[]'::jsonb, now()
                            )
                            """
                        ),
                        {
                            "id": uuid4(),
                            "plan_id": rej_id.id,
                            "plan_version": rej_ver.version,
                            "decision_id": rejected.id,
                            "content_hash": rej_ver.content_hash,
                            "principal": principal.subject,
                            "idempotency_key": f"raw-rej-{uuid4().hex}",
                            "request_hash": "a" * 64,
                        },
                    )

        # 3. Missing audit event prevents transaction commit
        with pytest.raises(DBAPIError):
            async with runtime.session_factory() as session:
                async with session.begin():
                    await session.execute(
                        text(
                            """
                            INSERT INTO experiment_plan_executions (
                                id, plan_id, plan_version, decision_id, content_hash,
                                principal_subject, idempotency_key, request_hash,
                                status, step_results_json, created_at
                            ) VALUES (
                                :id, :plan_id, :plan_version, :decision_id, :content_hash,
                                :principal, :idempotency_key, :request_hash,
                                'PENDING', '[]'::jsonb, now()
                            )
                            """
                        ),
                        {
                            "id": uuid4(),
                            "plan_id": identity.id,
                            "plan_version": version.version,
                            "decision_id": approved.id,
                            "content_hash": version.content_hash,
                            "principal": principal.subject,
                            "idempotency_key": f"missing-audit-{uuid4().hex}",
                            "request_hash": "b" * 64,
                        },
                    )

        # 4. Audit insertion failure rolls back execution creation AND state transition
        suffix = uuid4().hex
        fn_name = f"test_fail_exec_audit_{suffix}"
        trg_name = f"test_fail_exec_audit_{suffix}"
        async with runtime.engine.begin() as connection:
            await connection.execute(text(
                f"""
                CREATE FUNCTION {fn_name}()
                RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    RAISE EXCEPTION 'injected execution audit failure';
                END;
                $$;
                """
            ))
            await connection.execute(text(
                f"""
                CREATE TRIGGER {trg_name}
                BEFORE INSERT ON experiment_plan_execution_audit
                FOR EACH ROW EXECUTE FUNCTION {fn_name}();
                """
            ))
        try:
            with pytest.raises(DBAPIError):
                await create_execution_intent(
                    runtime.session_factory,
                    principal=principal,
                    plan_id=identity.id,
                    plan_version=version.version,
                    decision_id=approved.id,
                    content_hash=version.content_hash,
                    idempotency_key=f"pg-exec-create-fail-{suffix}",
                )
        finally:
            async with runtime.engine.begin() as connection:
                await connection.execute(text(
                    f"DROP TRIGGER IF EXISTS {trg_name} ON experiment_plan_execution_audit"
                ))
                await connection.execute(text(f"DROP FUNCTION IF EXISTS {fn_name}()"))

        async with runtime.session_factory() as session:
            async with session.begin():
                assert await session.scalar(
                    text("SELECT count(*) FROM experiment_plan_executions WHERE plan_id = :id"),
                    {"id": identity.id},
                ) == 0

        # 5. Create execution intent, verify replay & idempotency conflict
        created, was_idempotent = await create_execution_intent(
            runtime.session_factory,
            principal=principal,
            plan_id=identity.id,
            plan_version=version.version,
            decision_id=approved.id,
            content_hash=version.content_hash,
            idempotency_key=f"pg-exec-1-{suffix}",
        )
        assert was_idempotent is False
        assert created.status == ExecutionStatus.PENDING

        replay, was_idempotent = await create_execution_intent(
            runtime.session_factory,
            principal=principal,
            plan_id=identity.id,
            plan_version=version.version,
            decision_id=approved.id,
            content_hash=version.content_hash,
            idempotency_key=f"pg-exec-1-{suffix}",
        )
        assert was_idempotent is True and replay.id == created.id

        with pytest.raises(ExecutionIdempotencyConflictError):
            await create_execution_intent(
                runtime.session_factory,
                principal=principal,
                plan_id=identity.id,
                plan_version=version.version,
                decision_id=approved.id,
                content_hash="c" * 64,
                idempotency_key=f"pg-exec-1-{suffix}",
            )

        # 6. Identity column immutability while PENDING
        with pytest.raises(DBAPIError):
            async with runtime.session_factory() as session:
                async with session.begin():
                    await session.execute(
                        text("UPDATE experiment_plan_executions SET content_hash = :v WHERE id = :id"),
                        {"v": "d" * 64, "id": created.id},
                    )

        # 7. Audit insertion failure rolls back state transition (PENDING stays PENDING)
        async with runtime.engine.begin() as connection:
            await connection.execute(text(
                f"""
                CREATE FUNCTION {fn_name}()
                RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    RAISE EXCEPTION 'injected transition audit failure';
                END;
                $$;
                """
            ))
            await connection.execute(text(
                f"""
                CREATE TRIGGER {trg_name}
                BEFORE INSERT ON experiment_plan_execution_audit
                FOR EACH ROW EXECUTE FUNCTION {fn_name}();
                """
            ))
        try:
            with pytest.raises(DBAPIError):
                await transition_execution_state(
                    runtime.session_factory,
                    principal=principal,
                    execution_id=created.id,
                    to_status=ExecutionStatus.IN_PROGRESS,
                )
        finally:
            async with runtime.engine.begin() as connection:
                await connection.execute(text(
                    f"DROP TRIGGER IF EXISTS {trg_name} ON experiment_plan_execution_audit"
                ))
                await connection.execute(text(f"DROP FUNCTION IF EXISTS {fn_name}()"))

        async with runtime.session_factory() as session:
            async with session.begin():
                current_exec = await get_execution(session, identity.id, created.id, principal)
                assert current_exec is not None
                assert current_exec.status == ExecutionStatus.PENDING
                assert len(current_exec.audit_trail) == 1

        # 8. Valid transitions: PENDING -> IN_PROGRESS -> SUCCEEDED & terminal immutability
        started = await transition_execution_state(
            runtime.session_factory,
            principal=principal,
            execution_id=created.id,
            to_status=ExecutionStatus.IN_PROGRESS,
        )
        assert started.status == ExecutionStatus.IN_PROGRESS

        # Interrupted IN_PROGRESS blocks a second execution
        with pytest.raises(ExecutionConflictError):
            await create_execution_intent(
                runtime.session_factory,
                principal=principal,
                plan_id=identity.id,
                plan_version=version.version,
                decision_id=approved.id,
                content_hash=version.content_hash,
                idempotency_key=f"pg-exec-blocked-{suffix}",
            )

        succeeded = await transition_execution_state(
            runtime.session_factory,
            principal=principal,
            execution_id=created.id,
            to_status=ExecutionStatus.SUCCEEDED,
            step_results=[{"step": "create_option", "verified": True}],
        )
        assert succeeded.status == ExecutionStatus.SUCCEEDED
        assert len(succeeded.audit_trail) == 3

        # Terminal immutability & DELETE rejection & audit immutability
        for stmt, params in (
            ("UPDATE experiment_plan_executions SET status = 'FAILED' WHERE id = :id", {"id": created.id}),
            ("DELETE FROM experiment_plan_executions WHERE id = :id", {"id": created.id}),
            ("UPDATE experiment_plan_execution_audit SET to_status = 'FAILED' WHERE execution_id = :id", {"id": created.id}),
            ("DELETE FROM experiment_plan_execution_audit WHERE execution_id = :id", {"id": created.id}),
        ):
            with pytest.raises(DBAPIError):
                async with runtime.session_factory() as session:
                    async with session.begin():
                        await session.execute(text(stmt), params)

        # 9. Concurrent execution creation race (distinct idempotency keys)
        race_plan, race_report = _build_approvable_plan_and_report(f"PG exec race {uuid4().hex}")
        async with transaction_scope(runtime.session_factory) as session:
            race_id, race_ver = await create_plan(session, principal, race_plan)
        race_approved, _ = await record_plan_decision(
            runtime.session_factory,
            principal=principal,
            plan_id=race_id.id,
            plan_version=race_ver.version,
            content_hash=race_ver.content_hash,
            decision_type=DecisionType.APPROVED,
            idempotency_key=f"pg-race-exec-app-{uuid4().hex}",
            revalidation=build_revalidation_snapshot(
                race_id.id, race_ver.version, race_ver.content_hash, race_report,
            ),
        )
        barrier = asyncio.Barrier(2)

        async def _race_exec(tag: str):
            await asyncio.wait_for(barrier.wait(), timeout=5.0)
            try:
                saved, _ = await create_execution_intent(
                    runtime.session_factory,
                    principal=principal,
                    plan_id=race_id.id,
                    plan_version=race_ver.version,
                    decision_id=race_approved.id,
                    content_hash=race_ver.content_hash,
                    idempotency_key=f"pg-race-exec-{tag}-{uuid4().hex}",
                )
                return ("winner", saved)
            except ExecutionConflictError as exc:
                return ("conflict", exc)

        race_results = await asyncio.wait_for(
            asyncio.gather(_race_exec("a"), _race_exec("b")),
            timeout=15.0,
        )
        assert sum(1 for r in race_results if r[0] == "winner") == 1
        assert sum(1 for r in race_results if r[0] == "conflict") == 1
        async with runtime.session_factory() as session:
            async with session.begin():
                assert await session.scalar(
                    text("SELECT count(*) FROM experiment_plan_executions WHERE plan_id = :id"),
                    {"id": race_id.id},
                ) == 1
                assert await session.scalar(
                    text("SELECT count(*) FROM experiment_plan_execution_audit WHERE plan_id = :id"),
                    {"id": race_id.id},
                ) == 1
    finally:
        await runtime.dispose()
