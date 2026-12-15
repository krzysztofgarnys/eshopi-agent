"""Add explicit reminder authorization and durable scheduling records."""

import sqlalchemy as sa

from alembic import op

revision = "0002_scheduled_reminders"
down_revision = "0001_task_management"


def upgrade() -> None:
    op.add_column(
        "tasks", sa.Column("next_due_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index(
        "ix_tasks_next_due_at_id",
        "tasks",
        ["next_due_at", "id"],
        postgresql_where=sa.text("next_due_at IS NOT NULL"),
    )
    op.create_table(
        "reminder_delivery_grants",
        sa.Column(
            "task_id",
            sa.Uuid(),
            sa.ForeignKey("tasks.id", ondelete="CASCADE"),
            nullable=False,
            primary_key=True,
        ),
        sa.Column("id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("bot_id", sa.BigInteger(), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(24), nullable=False),
        sa.Column("authorized_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("held_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("hold_reason", sa.String(40), nullable=True),
        sa.CheckConstraint(
            "actor_id > 0 AND bot_id > 0 AND chat_id > 0 AND action = 'send_reminder'",
            name="ck_reminder_delivery_grants_scope",
        ),
        sa.CheckConstraint(
            "(held_at IS NULL) = (hold_reason IS NULL)",
            name="ck_reminder_delivery_grants_hold",
        ),
    )

    op.create_table(
        "scheduled_occurrences",
        sa.Column("id", sa.Uuid(), nullable=False, primary_key=True),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("task_type", sa.String(64), nullable=False),
        sa.Column("grant_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("claim_token", sa.Uuid(), nullable=True),
        sa.Column("claim_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.String(40), nullable=True),
        sa.CheckConstraint(
            "actor_id > 0 AND length(btrim(task_type)) > 0",
            name="ck_scheduled_occurrences_actor_type",
        ),
        sa.CheckConstraint(
            "status IN ('ready', 'claimed', 'dispatching', 'retry_wait', 'delivered', 'failed', 'canceled', 'missed', 'review_required')",
            name="ck_scheduled_occurrences_status",
        ),
        sa.CheckConstraint(
            "(claim_token IS NOT NULL) = (status IN ('claimed', 'dispatching')) AND (claim_until IS NOT NULL) = (claim_token IS NOT NULL)",
            name="ck_scheduled_occurrences_claim",
        ),
        sa.CheckConstraint(
            "(ready_at IS NOT NULL) = (status IN ('ready', 'retry_wait'))",
            name="ck_scheduled_occurrences_ready",
        ),
        sa.CheckConstraint(
            "(reason IS NOT NULL) = (status IN ('failed', 'canceled', 'missed', 'review_required'))",
            name="ck_scheduled_occurrences_reason",
        ),
        sa.UniqueConstraint("task_id", "due_at", name="uq_scheduled_occurrences_due"),
    )
    op.create_index(
        "ix_scheduled_occurrences_open_task",
        "scheduled_occurrences",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text(
            "status IN ('ready', 'claimed', 'dispatching', 'retry_wait')"
        ),
    )
    op.create_index(
        "ix_scheduled_occurrences_ready",
        "scheduled_occurrences",
        ["actor_id", "ready_at", "id"],
        postgresql_where=sa.text("ready_at IS NOT NULL"),
    )
    op.create_index(
        "ix_scheduled_occurrences_expiry",
        "scheduled_occurrences",
        ["actor_id", "claim_until", "id"],
        postgresql_where=sa.text("claim_until IS NOT NULL"),
    )

    op.create_table(
        "execution_attempts",
        sa.Column(
            "occurrence_id",
            sa.Uuid(),
            sa.ForeignKey("scheduled_occurrences.id"),
            nullable=False,
            primary_key=True,
        ),
        sa.Column("number", sa.SmallInteger(), nullable=False, primary_key=True),
        sa.Column("dispatch_token", sa.Uuid(), nullable=False, unique=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(22), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_reference", sa.String(64), nullable=True),
        sa.Column("reason", sa.String(40), nullable=True),
        sa.CheckConstraint(
            "number BETWEEN 1 AND 3", name="ck_execution_attempts_number"
        ),
        sa.CheckConstraint(
            "status IN ('dispatching', 'delivered', 'temporary_rejection', 'permanent_rejection', 'uncertain')",
            name="ck_execution_attempts_status",
        ),
        sa.CheckConstraint(
            "(finished_at IS NULL) = (status = 'dispatching') AND (finished_at IS NULL OR finished_at >= started_at)",
            name="ck_execution_attempts_finished",
        ),
        sa.CheckConstraint(
            "(provider_reference IS NOT NULL) = (status = 'delivered') AND (provider_reference IS NULL OR length(btrim(provider_reference)) > 0)",
            name="ck_execution_attempts_reference",
        ),
        sa.CheckConstraint(
            "(reason IS NOT NULL) = (status IN ('temporary_rejection', 'permanent_rejection', 'uncertain'))",
            name="ck_execution_attempts_reason",
        ),
    )

    op.create_table(
        "missed_occurrence_summaries",
        sa.Column("id", sa.Uuid(), nullable=False, primary_key=True),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("task_type", sa.String(64), nullable=False),
        sa.Column("grant_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("first_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cutoff_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_local_slot", sa.DateTime(), nullable=True),
        sa.Column("last_local_slot", sa.DateTime(), nullable=True),
        sa.Column("time_zone", sa.String(64), nullable=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "length(btrim(task_type)) > 0", name="ck_missed_occurrence_summaries_type"
        ),
        sa.CheckConstraint(
            "(kind = 'overdue' AND first_due_at IS NOT NULL AND cutoff_at IS NOT NULL AND cutoff_at > first_due_at AND first_local_slot IS NULL AND last_local_slot IS NULL AND time_zone IS NULL) OR (kind = 'local_time_gap' AND first_due_at IS NULL AND cutoff_at IS NULL AND first_local_slot IS NOT NULL AND last_local_slot IS NOT NULL AND last_local_slot >= first_local_slot AND time_zone IS NOT NULL)",
            name="ck_missed_occurrence_summaries_bounds",
        ),
    )


def downgrade() -> None:
    op.drop_table("missed_occurrence_summaries")
    op.drop_table("execution_attempts")
    op.drop_table("scheduled_occurrences")
    op.drop_table("reminder_delivery_grants")
    op.drop_index("ix_tasks_next_due_at_id", table_name="tasks")
    op.drop_column("tasks", "next_due_at")
