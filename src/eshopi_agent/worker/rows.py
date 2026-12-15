"""PostgreSQL records for scheduling, authorization, and durable execution evidence."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class GrantRow(Base):
    __tablename__ = "reminder_delivery_grants"
    __table_args__ = (
        CheckConstraint(
            "actor_id > 0 AND bot_id > 0 AND chat_id > 0 AND action = 'send_reminder'",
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
            "status IN ('ready', 'claimed', 'dispatching', 'retry_wait', 'delivered', 'failed', 'canceled', 'missed', 'review_required')",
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
            "(reason IS NOT NULL) = (status IN ('failed', 'canceled', 'missed', 'review_required'))",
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


class AttemptRow(Base):
    __tablename__ = "execution_attempts"
    __table_args__ = (
        CheckConstraint("number BETWEEN 1 AND 3", name="ck_execution_attempts_number"),
        CheckConstraint(
            "status IN ('dispatching', 'delivered', 'temporary_rejection', 'permanent_rejection', 'uncertain')",
            name="ck_execution_attempts_status",
        ),
        CheckConstraint(
            "(finished_at IS NULL) = (status = 'dispatching') AND (finished_at IS NULL OR finished_at >= started_at)",
            name="ck_execution_attempts_finished",
        ),
        CheckConstraint(
            "(provider_reference IS NOT NULL) = (status = 'delivered') AND (provider_reference IS NULL OR length(btrim(provider_reference)) > 0)",
            name="ck_execution_attempts_reference",
        ),
        CheckConstraint(
            "(reason IS NOT NULL) = (status IN ('temporary_rejection', 'permanent_rejection', 'uncertain'))",
            name="ck_execution_attempts_reason",
        ),
    )

    occurrence_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("scheduled_occurrences.id"), primary_key=True
    )
    number: Mapped[int] = mapped_column(SmallInteger(), primary_key=True)
    dispatch_token: Mapped[UUID] = mapped_column(Uuid(), unique=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(22))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider_reference: Mapped[str | None] = mapped_column(String(64))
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
