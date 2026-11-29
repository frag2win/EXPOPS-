"""Persist controlled executions and append-only execution audit records.

Revision ID: m5_1_executions
Revises: m4_5_decisions
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "m5_1_executions"
down_revision: Union[str, None] = "m4_5_decisions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "experiment_plan_executions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("plan_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("plan_version", sa.Integer(), nullable=False),
        sa.Column("decision_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("principal_subject", sa.String(length=255), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("step_results_json", postgresql.JSONB(), nullable=False),
        sa.Column("failure_code", sa.String(length=64), nullable=True),
        sa.Column("failure_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "plan_version >= 1",
            name="ck_experiment_plan_execution_version_positive",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'IN_PROGRESS', 'SUCCEEDED', 'PARTIAL_FAILURE', 'FAILED')",
            name="ck_experiment_plan_execution_status",
        ),
        sa.CheckConstraint(
            "length(content_hash) = 64",
            name="ck_experiment_plan_execution_hash_length",
        ),
        sa.CheckConstraint(
            "length(request_hash) = 64",
            name="ck_experiment_plan_execution_request_hash_length",
        ),
        sa.CheckConstraint(
            "length(btrim(idempotency_key)) BETWEEN 1 AND 128",
            name="ck_experiment_plan_execution_idempotency_key",
        ),
        sa.CheckConstraint(
            "(status = 'PENDING' AND started_at IS NULL AND completed_at IS NULL "
            "AND failure_code IS NULL AND failure_message IS NULL) "
            "OR (status = 'IN_PROGRESS' AND started_at IS NOT NULL AND completed_at IS NULL "
            "AND failure_code IS NULL AND failure_message IS NULL) "
            "OR (status = 'SUCCEEDED' AND started_at IS NOT NULL AND completed_at IS NOT NULL "
            "AND failure_code IS NULL AND failure_message IS NULL) "
            "OR (status IN ('PARTIAL_FAILURE', 'FAILED') AND completed_at IS NOT NULL "
            "AND failure_code IS NOT NULL AND length(btrim(failure_code)) > 0)",
            name="ck_experiment_plan_execution_lifecycle",
        ),
        sa.ForeignKeyConstraint(
            ["decision_id", "plan_id", "plan_version"],
            [
                "experiment_plan_decisions.id",
                "experiment_plan_decisions.plan_id",
                "experiment_plan_decisions.plan_version",
            ],
            name="fk_experiment_plan_execution_decision",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["plan_id", "plan_version"],
            ["experiment_plan_versions.plan_id", "experiment_plan_versions.version"],
            name="fk_experiment_plan_execution_version",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "plan_id",
            "plan_version",
            name="uq_experiment_plan_execution_version",
        ),
        sa.UniqueConstraint(
            "id",
            "plan_id",
            "plan_version",
            "decision_id",
            name="uq_experiment_plan_execution_audit_target",
        ),
        sa.UniqueConstraint(
            "principal_subject",
            "idempotency_key",
            name="uq_experiment_plan_execution_idempotency",
        ),
    )
    op.create_index(
        "ix_experiment_plan_executions_plan_created",
        "experiment_plan_executions",
        ["plan_id", "created_at", "id"],
    )

    op.create_table(
        "experiment_plan_execution_audit",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("execution_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("plan_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("plan_version", sa.Integer(), nullable=False),
        sa.Column("decision_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("from_status", sa.String(length=24), nullable=True),
        sa.Column("to_status", sa.String(length=24), nullable=False),
        sa.Column("actor_subject", sa.String(length=255), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("audit_hash", sa.String(length=64), nullable=False),
        sa.Column("idempotency_reference", sa.String(length=64), nullable=False),
        sa.Column("metadata_json", postgresql.JSONB(), nullable=False),
        sa.CheckConstraint(
            "event_type IN ('EXECUTION_CREATED', 'EXECUTION_STARTED', "
            "'EXECUTION_SUCCEEDED', 'EXECUTION_PARTIAL_FAILURE', 'EXECUTION_FAILED')",
            name="ck_experiment_plan_execution_audit_event_type",
        ),
        sa.CheckConstraint(
            "(event_type = 'EXECUTION_CREATED' AND from_status IS NULL AND to_status = 'PENDING') "
            "OR (event_type = 'EXECUTION_STARTED' AND from_status = 'PENDING' AND to_status = 'IN_PROGRESS') "
            "OR (event_type = 'EXECUTION_SUCCEEDED' AND from_status = 'IN_PROGRESS' AND to_status = 'SUCCEEDED') "
            "OR (event_type = 'EXECUTION_PARTIAL_FAILURE' AND from_status = 'IN_PROGRESS' AND to_status = 'PARTIAL_FAILURE') "
            "OR (event_type = 'EXECUTION_FAILED' AND from_status IN ('PENDING', 'IN_PROGRESS') AND to_status = 'FAILED')",
            name="ck_experiment_plan_execution_audit_transition_consistency",
        ),
        sa.CheckConstraint(
            "length(content_hash) = 64",
            name="ck_experiment_plan_execution_audit_hash_length",
        ),
        sa.CheckConstraint(
            "length(audit_hash) = 64",
            name="ck_experiment_plan_execution_audit_integrity_hash_length",
        ),
        sa.CheckConstraint(
            "length(idempotency_reference) = 64",
            name="ck_experiment_plan_execution_audit_idempotency_reference_length",
        ),
        sa.ForeignKeyConstraint(
            ["execution_id", "plan_id", "plan_version", "decision_id"],
            [
                "experiment_plan_executions.id",
                "experiment_plan_executions.plan_id",
                "experiment_plan_executions.plan_version",
                "experiment_plan_executions.decision_id",
            ],
            name="fk_experiment_plan_execution_audit_execution",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["plan_id", "plan_version"],
            ["experiment_plan_versions.plan_id", "experiment_plan_versions.version"],
            name="fk_experiment_plan_execution_audit_version",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "execution_id",
            "event_type",
            name="uq_experiment_plan_execution_audit_transition",
        ),
    )
    op.create_index(
        "ix_experiment_plan_execution_audit_execution_occurred",
        "experiment_plan_execution_audit",
        ["execution_id", "occurred_at", "id"],
    )
    op.create_index(
        "ix_experiment_plan_execution_audit_plan_occurred",
        "experiment_plan_execution_audit",
        ["plan_id", "occurred_at", "id"],
    )

    op.execute(
        """
        CREATE FUNCTION validate_experiment_plan_execution_insert()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        DECLARE
            decision_row RECORD;
        BEGIN
            SELECT decision_type, content_hash
            INTO decision_row
            FROM experiment_plan_decisions
            WHERE id = NEW.decision_id
              AND plan_id = NEW.plan_id
              AND plan_version = NEW.plan_version;

            IF NOT FOUND OR decision_row.decision_type <> 'APPROVED' THEN
                RAISE EXCEPTION 'Execution requires an APPROVED decision for the exact plan version'
                    USING ERRCODE = '23514';
            END IF;

            IF decision_row.content_hash <> NEW.content_hash THEN
                RAISE EXCEPTION 'Execution content_hash must match the approved decision content_hash'
                    USING ERRCODE = '23514';
            END IF;

            IF NEW.status <> 'PENDING' THEN
                RAISE EXCEPTION 'New executions must start in PENDING status'
                    USING ERRCODE = '23514';
            END IF;

            RETURN NEW;
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER experiment_plan_executions_validate_insert
        BEFORE INSERT ON experiment_plan_executions
        FOR EACH ROW EXECUTE FUNCTION validate_experiment_plan_execution_insert();
        """
    )

    op.execute(
        """
        CREATE FUNCTION enforce_experiment_plan_execution_transitions()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Experiment plan executions cannot be deleted'
                    USING ERRCODE = '55000';
            END IF;

            IF NEW.id IS DISTINCT FROM OLD.id
               OR NEW.plan_id IS DISTINCT FROM OLD.plan_id
               OR NEW.plan_version IS DISTINCT FROM OLD.plan_version
               OR NEW.decision_id IS DISTINCT FROM OLD.decision_id
               OR NEW.content_hash IS DISTINCT FROM OLD.content_hash
               OR NEW.principal_subject IS DISTINCT FROM OLD.principal_subject
               OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
               OR NEW.request_hash IS DISTINCT FROM OLD.request_hash
               OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
                RAISE EXCEPTION 'Execution identity and binding columns are immutable'
                    USING ERRCODE = '55000';
            END IF;

            IF OLD.status IN ('SUCCEEDED', 'PARTIAL_FAILURE', 'FAILED') THEN
                RAISE EXCEPTION 'Terminal execution records are immutable'
                    USING ERRCODE = '55000';
            END IF;

            IF OLD.status = 'PENDING' AND NEW.status IN ('IN_PROGRESS', 'FAILED') THEN
                RETURN NEW;
            END IF;

            IF OLD.status = 'IN_PROGRESS' AND NEW.status IN ('SUCCEEDED', 'PARTIAL_FAILURE', 'FAILED') THEN
                IF NEW.started_at IS DISTINCT FROM OLD.started_at THEN
                    RAISE EXCEPTION 'Execution started_at is immutable once set'
                        USING ERRCODE = '55000';
                END IF;
                RETURN NEW;
            END IF;

            RAISE EXCEPTION 'Invalid execution state transition from % to %', OLD.status, NEW.status
                USING ERRCODE = '55000';
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER experiment_plan_executions_enforce_transitions
        BEFORE UPDATE OR DELETE ON experiment_plan_executions
        FOR EACH ROW EXECUTE FUNCTION enforce_experiment_plan_execution_transitions();
        """
    )

    op.execute(
        """
        CREATE FUNCTION reject_experiment_plan_execution_audit_mutation()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            RAISE EXCEPTION 'Experiment plan execution audit records are append-only'
                USING ERRCODE = '55000';
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER experiment_plan_execution_audit_immutable
        BEFORE UPDATE OR DELETE ON experiment_plan_execution_audit
        FOR EACH ROW EXECUTE FUNCTION reject_experiment_plan_execution_audit_mutation();
        """
    )

    op.execute(
        """
        CREATE FUNCTION require_experiment_plan_execution_audit()
        RETURNS trigger
        LANGUAGE plpgsql
        AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM experiment_plan_execution_audit
                WHERE execution_id = NEW.id
                  AND to_status = NEW.status
                  AND (
                      (TG_OP = 'INSERT' AND from_status IS NULL)
                      OR (TG_OP = 'UPDATE' AND from_status IS NOT NULL)
                  )
            ) THEN
                RAISE EXCEPTION 'Experiment plan execution state requires a matching audit record'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER experiment_plan_execution_audit_required
        AFTER INSERT OR UPDATE ON experiment_plan_executions
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION require_experiment_plan_execution_audit();
        """
    )


def downgrade() -> None:
    raise RuntimeError(
        "M5.1 executions are immutable; downgrade would discard execution and audit records."
    )
