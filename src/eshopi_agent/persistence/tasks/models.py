"""Task, schedule, occurrence, and mutation receipt mappings.

Import the referenced model groups so foreign keys resolve in isolation.
"""

from datetime import datetime, time
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Time,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

import eshopi_agent.persistence.email.account_models  # noqa: F401
from eshopi_agent.persistence.base import Base
from eshopi_agent.shared.tasks import (
    Definition,
    DeliveryState,
    EmailTarget,
    Frequency,
    Schedule,
    State,
    Task,
)


class TaskRow(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint("owner_id > 0", name="ck_tasks_owner"),
        CheckConstraint(
            "(task_type = 'reminder' AND email_account_id IS NULL "
            "AND reminder_text IS NOT NULL AND length(btrim(reminder_text)) > 0) OR "
            "(task_type = 'email_monitor' AND email_account_id IS NOT NULL AND reminder_text IS NULL) OR "
            "(task_type = 'workflow' AND email_account_id IS NULL AND reminder_text IS NULL)",
            name="ck_tasks_type",
        ),
        CheckConstraint("length(btrim(name)) > 0", name="ck_tasks_name"),
        CheckConstraint("state IN ('enabled', 'paused')", name="ck_tasks_state"),
        CheckConstraint(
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
        Index("ix_tasks_owner_id_id", "owner_id", "id"),
        Index(
            "ix_tasks_enabled_email_account",
            "email_account_id",
            unique=True,
            postgresql_where=text("task_type = 'email_monitor' AND state = 'enabled'"),
        ),
        Index(
            "ix_tasks_next_due_at_id",
            "next_due_at",
            "id",
            postgresql_where=text("next_due_at IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    owner_id: Mapped[int] = mapped_column(BigInteger)
    task_type: Mapped[str] = mapped_column(String(16))
    email_account_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("email_accounts.id", name="fk_tasks_email_account")
    )
    name: Mapped[str] = mapped_column(String(80))
    reminder_text: Mapped[str | None] = mapped_column(String(400))
    frequency: Mapped[str] = mapped_column(String(8))
    interval_minutes: Mapped[int | None] = mapped_column(Integer)
    weekday: Mapped[int | None] = mapped_column(SmallInteger)
    local_time: Mapped[time | None] = mapped_column(Time)
    time_zone: Mapped[str | None] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(7))
    next_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def schedule(self) -> Schedule:
        return Schedule(
            Frequency(self.frequency),
            self.interval_minutes,
            self.weekday,
            self.local_time,
            self.time_zone,
        )

    def definition(
        self,
        delivery: DeliveryState = DeliveryState.UNAUTHORIZED,
        email: EmailTarget | None = None,
        hold_reason: str | None = None,
    ) -> Task:
        return Task(
            self.id,
            Definition(self.name, self.reminder_text or "", self.schedule(), email),
            State(self.state),
            delivery,
            hold_reason,
        )


class ReceiptRow(Base):
    __tablename__ = "mutation_receipts"

    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(actor_id,chat_id,bot_id,operation,task_id,original_generation,resulting_generation,outcome,preview_fingerprint)=0 OR "
            "(actor_id IS NOT NULL AND actor_id>0 AND chat_id IS NOT NULL AND chat_id>0 AND bot_id IS NOT NULL AND bot_id>0 AND operation IS NOT NULL AND length(operation)>0 AND outcome IS NOT NULL AND length(outcome)>0 AND preview_fingerprint IS NOT NULL AND preview_fingerprint ~ '^[0-9a-f]{64}$')",
            name="ck_receipt_snapshot",
        ),
    )
    delivery_key: Mapped[str] = mapped_column(String(71), primary_key=True)
    actor_id: Mapped[int | None] = mapped_column(BigInteger)
    chat_id: Mapped[int | None] = mapped_column(BigInteger)
    bot_id: Mapped[int | None] = mapped_column(BigInteger)
    operation: Mapped[str | None] = mapped_column(String(40))
    task_id: Mapped[UUID | None]
    original_generation: Mapped[UUID | None]
    resulting_generation: Mapped[UUID | None]
    outcome: Mapped[str | None] = mapped_column(String(40))
    preview_fingerprint: Mapped[str | None] = mapped_column(String(64))


class GrantRow(Base):
    __tablename__ = "reminder_delivery_grants"
    __table_args__ = (
        CheckConstraint(
            "actor_id > 0 AND bot_id > 0 AND chat_id > 0 AND "
            "((action IN ('send_reminder', 'run_workflow') AND email_account_id IS NULL AND account_generation IS NULL) OR "
            "(action IN ('email_read_notify', 'email_classify_notify') AND email_account_id IS NOT NULL "
            "AND account_generation IS NOT NULL AND account_generation > 0))",
            name="ck_reminder_delivery_grants_scope",
        ),
        CheckConstraint(
            "(held_at IS NULL) = (hold_reason IS NULL)",
            name="ck_reminder_delivery_grants_hold",
        ),
    )

    task_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True
    )
    id: Mapped[UUID] = mapped_column(Uuid(), unique=True)
    actor_id: Mapped[int] = mapped_column(BigInteger())
    bot_id: Mapped[int] = mapped_column(BigInteger())
    chat_id: Mapped[int] = mapped_column(BigInteger())
    action: Mapped[str] = mapped_column(String(24))
    email_account_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("email_accounts.id", name="fk_delivery_grants_email_account")
    )
    account_generation: Mapped[int | None] = mapped_column(BigInteger)
    authorized_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    held_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    hold_reason: Mapped[str | None] = mapped_column(String(40))


class OccurrenceRow(Base):
    __tablename__ = "scheduled_occurrences"
    __table_args__ = (
        CheckConstraint(
            "actor_id > 0 AND length(btrim(task_type)) > 0",
            name="ck_scheduled_occurrences_actor_type",
        ),
        CheckConstraint(
            "status IN ('ready', 'claimed', 'dispatching', 'retry_wait', 'delivered', 'failed', 'canceled', 'missed', 'review_required', 'completed')",
            name="ck_scheduled_occurrences_status",
        ),
        CheckConstraint(
            "(claim_token IS NOT NULL) = (status IN ('claimed', 'dispatching')) AND (claim_until IS NOT NULL) = (claim_token IS NOT NULL)",
            name="ck_scheduled_occurrences_claim",
        ),
        CheckConstraint(
            "(ready_at IS NOT NULL) = (status IN ('ready', 'retry_wait'))",
            name="ck_scheduled_occurrences_ready",
        ),
        CheckConstraint(
            "(reason IS NOT NULL) = (status IN ('failed', 'canceled', 'missed', 'review_required', 'completed'))",
            name="ck_scheduled_occurrences_reason",
        ),
        UniqueConstraint("task_id", "due_at", name="uq_scheduled_occurrences_due"),
        Index(
            "ix_scheduled_occurrences_open_task",
            "task_id",
            unique=True,
            postgresql_where=text(
                "status IN ('ready', 'claimed', 'dispatching', 'retry_wait')"
            ),
        ),
        Index(
            "ix_scheduled_occurrences_ready",
            "actor_id",
            "ready_at",
            "id",
            postgresql_where=text("ready_at IS NOT NULL"),
        ),
        Index(
            "ix_scheduled_occurrences_expiry",
            "actor_id",
            "claim_until",
            "id",
            postgresql_where=text("claim_until IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    task_id: Mapped[UUID] = mapped_column(Uuid())
    task_type: Mapped[str] = mapped_column(String(64))
    grant_id: Mapped[UUID] = mapped_column(Uuid())
    actor_id: Mapped[int] = mapped_column(BigInteger())
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(20))
    claim_token: Mapped[UUID | None] = mapped_column(Uuid())
    claim_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str | None] = mapped_column(String(40))


class MissedRow(Base):
    __tablename__ = "missed_occurrence_summaries"
    __table_args__ = (
        CheckConstraint(
            "length(btrim(task_type)) > 0", name="ck_missed_occurrence_summaries_type"
        ),
        CheckConstraint(
            "(kind = 'overdue' AND first_due_at IS NOT NULL AND cutoff_at IS NOT NULL AND cutoff_at > first_due_at AND first_local_slot IS NULL AND last_local_slot IS NULL AND time_zone IS NULL) OR (kind = 'local_time_gap' AND first_due_at IS NULL AND cutoff_at IS NULL AND first_local_slot IS NOT NULL AND last_local_slot IS NOT NULL AND last_local_slot >= first_local_slot AND time_zone IS NOT NULL)",
            name="ck_missed_occurrence_summaries_bounds",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True)
    task_id: Mapped[UUID] = mapped_column(Uuid())
    task_type: Mapped[str] = mapped_column(String(64))
    grant_id: Mapped[UUID] = mapped_column(Uuid())
    kind: Mapped[str] = mapped_column(String(16))
    first_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cutoff_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_local_slot: Mapped[datetime | None] = mapped_column(DateTime())
    last_local_slot: Mapped[datetime | None] = mapped_column(DateTime())
    time_zone: Mapped[str | None] = mapped_column(String(64))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
