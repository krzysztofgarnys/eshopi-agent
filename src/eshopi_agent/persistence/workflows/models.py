"""Canonical PostgreSQL mappings for workflow definitions, approvals and runs."""

from datetime import datetime
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

import eshopi_agent.persistence.tasks.models  # noqa: F401
from eshopi_agent.persistence.base import Base


class WorkflowDefinitionRow(Base):
    __tablename__ = "workflow_definitions"
    __table_args__ = (
        UniqueConstraint(
            "actor_id", "chat_id", "bot_id", "slug", name="uq_workflow_definition_slug"
        ),
        UniqueConstraint(
            "id", "actor_id", "chat_id", "bot_id", name="uq_workflow_definition_scope"
        ),
        CheckConstraint(
            "actor_id > 0 AND chat_id > 0 AND bot_id > 0",
            name="ck_workflow_definition_scope",
        ),
        CheckConstraint(
            "slug ~ '^[a-z][a-z0-9-]*$'", name="ck_workflow_definition_slug"
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    actor_id: Mapped[int] = mapped_column(BigInteger)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    bot_id: Mapped[int] = mapped_column(BigInteger)
    slug: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class WorkflowRevisionRow(Base):
    __tablename__ = "workflow_definition_revisions"
    __table_args__ = (
        UniqueConstraint(
            "definition_id", "revision", name="uq_workflow_revision_number"
        ),
        UniqueConstraint("definition_id", "id", name="uq_workflow_revision_definition"),
        CheckConstraint(
            "revision > 0 AND format_version > 0", name="ck_workflow_revision_versions"
        ),
        CheckConstraint(
            "digest ~ '^[0-9a-f]{64}$'", name="ck_workflow_revision_digest"
        ),
        CheckConstraint(
            "CASE WHEN jsonb_typeof(definition) = 'object' "
            "AND jsonb_typeof(definition->'steps') = 'array' "
            "THEN jsonb_array_length(definition->'steps') BETWEEN 1 AND 32 ELSE FALSE END",
            name="ck_workflow_revision_steps",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    definition_id: Mapped[UUID] = mapped_column(ForeignKey("workflow_definitions.id"))
    revision: Mapped[int]
    format_version: Mapped[int]
    definition: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    digest: Mapped[str] = mapped_column(String(64))
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class WorkflowScheduleApprovalRow(Base):
    __tablename__ = "workflow_schedule_approvals"
    __table_args__ = (
        UniqueConstraint(
            "task_id", "generation_id", name="uq_approval_task_generation"
        ),
        UniqueConstraint(
            "task_id",
            "generation_id",
            "definition_id",
            "revision_id",
            name="uq_approval_binding",
        ),
        UniqueConstraint("delivery_key", name="uq_approval_delivery"),
        ForeignKeyConstraint(
            ["definition_id", "revision_id"],
            [
                "workflow_definition_revisions.definition_id",
                "workflow_definition_revisions.id",
            ],
        ),
        CheckConstraint(
            "actor_id > 0 AND chat_id > 0 AND bot_id > 0", name="ck_approval_scope"
        ),
        CheckConstraint(
            "legacy_backfill = (delivery_key IS NULL) AND jsonb_typeof(effective_parameters)='object' AND jsonb_typeof(approved_targets)='object' AND jsonb_typeof(approved_actions)='array' AND jsonb_typeof(approved_purposes)='array'",
            name="ck_approval_snapshot",
        ),
        CheckConstraint(
            "jsonb_typeof(cadence)='object' AND cadence ? 'frequency' AND ((cadence->>'frequency'='interval' AND timezone IS NULL) OR (cadence->>'frequency' IN ('daily','weekly') AND timezone IS NOT NULL AND length(timezone)>0)) IS TRUE",
            name="ck_approval_cadence",
        ),
    )

    generation_id: Mapped[UUID] = mapped_column(primary_key=True)
    task_id: Mapped[UUID]
    definition_id: Mapped[UUID]
    revision_id: Mapped[UUID]
    delivery_key: Mapped[str | None] = mapped_column(
        String(71), ForeignKey("mutation_receipts.delivery_key")
    )
    actor_id: Mapped[int] = mapped_column(BigInteger)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    bot_id: Mapped[int] = mapped_column(BigInteger)
    effective_parameters: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    approved_actions: Mapped[list[JsonValue]] = mapped_column(JSONB)
    approved_targets: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    legacy_backfill: Mapped[bool]
    cadence: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    timezone: Mapped[str | None] = mapped_column(String(128))
    approved_purposes: Mapped[list[JsonValue]] = mapped_column(JSONB)


class WorkflowScheduleBindingRow(Base):
    __tablename__ = "workflow_schedule_bindings"
    __table_args__ = (
        Index(
            "uq_workflow_schedule_definition",
            "definition_id",
            unique=True,
            postgresql_where=text("singleton"),
        ),
        ForeignKeyConstraint(
            ["task_id", "grant_id", "definition_id", "revision_id"],
            [
                "workflow_schedule_approvals.task_id",
                "workflow_schedule_approvals.generation_id",
                "workflow_schedule_approvals.definition_id",
                "workflow_schedule_approvals.revision_id",
            ],
            name="fk_binding_approval",
        ),
        ForeignKeyConstraint(
            ["definition_id", "revision_id"],
            [
                "workflow_definition_revisions.definition_id",
                "workflow_definition_revisions.id",
            ],
            name="fk_workflow_schedule_revision",
        ),
        CheckConstraint(
            "jsonb_typeof(approved_actions) = 'array' "
            "AND (grant_id IS NOT NULL OR approved_actions = '[]'::jsonb)",
            name="ck_workflow_schedule_approval",
        ),
    )

    task_id: Mapped[UUID] = mapped_column(ForeignKey("tasks.id"), primary_key=True)
    definition_id: Mapped[UUID]
    revision_id: Mapped[UUID]
    singleton: Mapped[bool] = mapped_column(server_default=text("true"))
    grant_id: Mapped[UUID | None]
    approved_actions: Mapped[list[JsonValue]] = mapped_column(JSONB)


RUN_TERMINAL = "'succeeded', 'blocked', 'failed', 'review_required'"
RUN_ACTIVE = "'queued', 'running', 'waiting_retry', 'reconciling'"
STEP_TERMINAL = RUN_TERMINAL + ", 'skipped'"
STEP_OWNED = "'claimed', 'dispatching', 'reconciling'"
STEP_READY = "'ready', 'retry_wait'"


class WorkflowRunRow(Base):
    __tablename__ = "workflow_runs"
    effective_parameters: Mapped[dict[str, JsonValue]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    approved_targets: Mapped[dict[str, JsonValue]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    reporting_windows: Mapped[dict[str, JsonValue]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    trigger_instant: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint(
            "jsonb_typeof(effective_parameters)='object' AND jsonb_typeof(approved_targets)='object' AND jsonb_typeof(reporting_windows)='object'",
            name="ck_run_snapshot",
        ),
        ForeignKeyConstraint(
            ["definition_id", "actor_id", "chat_id", "bot_id"],
            [
                "workflow_definitions.id",
                "workflow_definitions.actor_id",
                "workflow_definitions.chat_id",
                "workflow_definitions.bot_id",
            ],
            name="fk_workflow_run_scope",
        ),
        ForeignKeyConstraint(
            ["definition_id", "revision_id"],
            [
                "workflow_definition_revisions.definition_id",
                "workflow_definition_revisions.id",
            ],
            name="fk_workflow_run_revision",
        ),
        UniqueConstraint(
            "actor_id",
            "chat_id",
            "bot_id",
            "manual_delivery_key",
            name="uq_workflow_run_manual",
        ),
        UniqueConstraint("occurrence_id", name="uq_workflow_run_occurrence"),
        Index(
            "ix_workflow_run_active_schedule",
            "schedule_task_id",
            unique=True,
            postgresql_where=text(
                f"schedule_task_id IS NOT NULL AND status IN ({RUN_ACTIVE})"
            ),
        ),
        CheckConstraint(
            "(trigger_kind = 'manual' AND manual_delivery_key IS NOT NULL "
            "AND occurrence_id IS NULL AND schedule_task_id IS NULL AND grant_id IS NULL) OR "
            "(trigger_kind = 'scheduled' AND manual_delivery_key IS NULL "
            "AND occurrence_id IS NOT NULL AND schedule_task_id IS NOT NULL AND grant_id IS NOT NULL)",
            name="ck_workflow_run_trigger",
        ),
        CheckConstraint(
            "jsonb_typeof(approved_actions) = 'array'", name="ck_workflow_run_approval"
        ),
        CheckConstraint(
            f"status IN ({RUN_ACTIVE}, {RUN_TERMINAL})", name="ck_workflow_run_status"
        ),
        CheckConstraint(
            f"(finished_at IS NOT NULL) = (status IN ({RUN_TERMINAL})) AND "
            "(safe_reason IS NOT NULL) = (status IN ('blocked', 'failed', 'review_required')) AND "
            "(status NOT IN ('running', 'waiting_retry', 'reconciling', 'succeeded') OR started_at IS NOT NULL)",
            name="ck_workflow_run_lifecycle",
        ),
        CheckConstraint(
            "updated_at >= created_at AND started_at >= created_at IS NOT FALSE AND "
            "finished_at >= coalesce(started_at, created_at) IS NOT FALSE AND "
            "updated_at >= started_at IS NOT FALSE AND updated_at >= finished_at IS NOT FALSE",
            name="ck_workflow_run_times",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    actor_id: Mapped[int] = mapped_column(BigInteger)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    bot_id: Mapped[int] = mapped_column(BigInteger)
    definition_id: Mapped[UUID]
    revision_id: Mapped[UUID]
    trigger_kind: Mapped[str] = mapped_column(String(9))
    manual_delivery_key: Mapped[str | None] = mapped_column(
        ForeignKey("mutation_receipts.delivery_key")
    )
    occurrence_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("scheduled_occurrences.id")
    )
    schedule_task_id: Mapped[UUID | None]
    grant_id: Mapped[UUID | None]
    approved_actions: Mapped[list[JsonValue]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    safe_reason: Mapped[str | None] = mapped_column(String(40))


class WorkflowStepRow(Base):
    __tablename__ = "workflow_step_runs"
    processing_counts: Mapped[dict[str, int]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    __table_args__ = (
        CheckConstraint(
            """jsonb_typeof(processing_counts)='object' AND octet_length(processing_counts::text)<=4096 AND NOT jsonb_path_exists(processing_counts, '$.* ? (@.type() != "number" || @ < 0 || @ > 2147483647 || @ != @.floor())')""",
            name="ck_step_counts",
        ),
        UniqueConstraint("run_id", "step_id", name="uq_workflow_step_identity"),
        Index(
            "ix_workflow_step_active",
            "run_id",
            unique=True,
            postgresql_where=text(f"status IN ({STEP_READY}, {STEP_OWNED})"),
        ),
        CheckConstraint(
            "position BETWEEN 1 AND 32 AND contract_version > 0 AND attempt_count >= 0",
            name="ck_workflow_step_counters",
        ),
        CheckConstraint(
            "step_id ~ '^[a-z][a-z0-9-]*$' AND skill_id ~ '^[a-z][a-z0-9_]*([.][a-z][a-z0-9_]*)+$'",
            name="ck_workflow_step_identifiers",
        ),
        CheckConstraint(
            f"status IN ('pending', {STEP_READY}, {STEP_OWNED}, {STEP_TERMINAL})",
            name="ck_workflow_step_status",
        ),
        CheckConstraint(
            f"(ready_at IS NOT NULL) = (status IN ({STEP_READY})) AND "
            f"(claim_token IS NOT NULL) = (status IN ({STEP_OWNED})) AND "
            "(claim_until IS NOT NULL) = (claim_token IS NOT NULL) AND "
            "(reconcile_until IS NOT NULL) = (status = 'reconciling') AND "
            f"(finished_at IS NOT NULL) = (status IN ({STEP_TERMINAL})) AND "
            "(output IS NOT NULL) = (status = 'succeeded') AND "
            "(safe_reason IS NOT NULL) = (status IN ('blocked', 'failed', 'review_required', 'skipped')) AND "
            f"(status NOT IN ({STEP_OWNED}, 'retry_wait', 'succeeded') OR started_at IS NOT NULL)",
            name="ck_workflow_step_lifecycle",
        ),
        CheckConstraint(
            "updated_at >= created_at AND started_at >= created_at IS NOT FALSE AND "
            "finished_at >= coalesce(started_at, created_at) IS NOT FALSE AND "
            "updated_at >= started_at IS NOT FALSE AND updated_at >= finished_at IS NOT FALSE",
            name="ck_workflow_step_times",
        ),
    )

    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("workflow_runs.id"), primary_key=True
    )
    position: Mapped[int] = mapped_column(primary_key=True)
    step_id: Mapped[str] = mapped_column(String(64))
    skill_id: Mapped[str] = mapped_column(String(96))
    contract_version: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_token: Mapped[UUID | None]
    claim_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reconcile_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int]
    output: Mapped[JsonValue] = mapped_column(JSONB(none_as_null=True), nullable=True)
    safe_reason: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkflowAttemptRow(Base):
    __tablename__ = "workflow_step_attempts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "position"],
            ["workflow_step_runs.run_id", "workflow_step_runs.position"],
            name="fk_workflow_attempt_step",
        ),
        CheckConstraint("number > 0", name="ck_workflow_attempt_number"),
        CheckConstraint(
            "outcome IN ('in_progress','succeeded','temporary_failure','permanent_failure',"
            "'blocked','abandoned','uncertain','checkpointed') AND (outcome <> 'checkpointed' OR intent_at IS NULL)",
            name="ck_workflow_attempt_outcome",
        ),
        CheckConstraint(
            "(finished_at IS NULL) = (outcome = 'in_progress') AND "
            "(outcome <> 'abandoned' OR intent_at IS NULL) AND "
            "(outcome <> 'uncertain' OR intent_at IS NOT NULL) AND "
            "(provider_reference IS NULL OR (intent_at IS NOT NULL AND "
            "outcome IN ('succeeded','permanent_failure')))",
            name="ck_workflow_attempt_lifecycle",
        ),
        CheckConstraint(
            "finished_at >= started_at IS NOT FALSE AND intent_at >= started_at IS NOT FALSE "
            "AND intent_at <= finished_at IS NOT FALSE",
            name="ck_workflow_attempt_times",
        ),
        Index(
            "ix_workflow_attempt_open",
            "run_id",
            "position",
            unique=True,
            postgresql_where=text("outcome = 'in_progress'"),
        ),
    )

    run_id: Mapped[UUID] = mapped_column(primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)
    number: Mapped[int] = mapped_column(primary_key=True)
    claim_token: Mapped[UUID]
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    intent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[str] = mapped_column(String(20))
    provider_reference: Mapped[str | None] = mapped_column(String(128))
