"""Create reminder definitions and independent mutation receipts."""

import sqlalchemy as sa

from alembic import op

revision = "0001_task_management"
down_revision = None


def upgrade() -> None:
    op.create_table(
        "tasks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("owner_id", sa.BigInteger(), nullable=False),
        sa.Column("task_type", sa.String(8), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("reminder_text", sa.String(400), nullable=False),
        sa.Column("frequency", sa.String(8), nullable=False),
        sa.Column("interval_minutes", sa.Integer()),
        sa.Column("weekday", sa.SmallInteger()),
        sa.Column("local_time", sa.Time()),
        sa.Column("time_zone", sa.String(64)),
        sa.Column("state", sa.String(7), nullable=False),
        sa.CheckConstraint("owner_id > 0", name="ck_tasks_owner"),
        sa.CheckConstraint("task_type = 'reminder'", name="ck_tasks_type"),
        sa.CheckConstraint("length(btrim(name)) > 0", name="ck_tasks_name"),
        sa.CheckConstraint("length(btrim(reminder_text)) > 0", name="ck_tasks_text"),
        sa.CheckConstraint("state IN ('enabled', 'paused')", name="ck_tasks_state"),
        sa.CheckConstraint(
            "(frequency = 'interval' AND interval_minutes IS NOT NULL AND "
            "interval_minutes > 0 AND weekday IS NULL AND local_time IS NULL "
            "AND time_zone IS NULL) OR "
            "(frequency IN ('daily', 'weekly') AND interval_minutes IS NULL AND "
            "local_time IS NOT NULL AND local_time < TIME '24:00' AND "
            "EXTRACT(SECOND FROM local_time) = 0 AND time_zone IS NOT NULL AND "
            "length(time_zone) > 0 AND ((frequency = 'daily' AND weekday IS NULL) OR "
            "(frequency = 'weekly' AND weekday IS NOT NULL AND weekday BETWEEN 1 AND 7)))",
            name="ck_tasks_schedule",
        ),
    )
    op.create_index("ix_tasks_owner_id_id", "tasks", ["owner_id", "id"])
    op.create_table(
        "mutation_receipts", sa.Column("delivery_key", sa.String(71), primary_key=True)
    )


def downgrade() -> None:
    op.drop_table("mutation_receipts")
    op.drop_index("ix_tasks_owner_id_id", table_name="tasks")
    op.drop_table("tasks")
