"""Operator limits and original-day submission evidence. Counts are derived."""

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

import eshopi_agent.persistence.email.monitoring_models  # noqa: F401
import eshopi_agent.persistence.email.reply_models  # noqa: F401
from eshopi_agent.persistence.base import Base


class AIAllowancePolicyRow(Base):
    __tablename__ = "ai_allowance_policies"
    __table_args__ = (
        CheckConstraint(
            "actor_id > 0 AND chat_id > 0 AND bot_id > 0", name="ck_policy_scope"
        ),
        CheckConstraint(
            "daily_limit>=0 AND revision>0 AND purpose IN ('classification','automated_drafting')",
            name="ck_policy_bounds",
        ),
    )

    actor_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    bot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    purpose: Mapped[str] = mapped_column(String(24), primary_key=True)
    daily_limit: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(BigInteger)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AIAllowancePolicyChangeRow(Base):
    __tablename__ = "ai_allowance_policy_changes"
    __table_args__ = (
        CheckConstraint(
            "daily_limit>=0 AND revision>0 AND purpose IN ('classification','automated_drafting')",
            name="ck_policy_change_bounds",
        ),
        ForeignKeyConstraint(
            ["actor_id", "chat_id", "bot_id", "purpose"],
            [
                "ai_allowance_policies.actor_id",
                "ai_allowance_policies.chat_id",
                "ai_allowance_policies.bot_id",
                "ai_allowance_policies.purpose",
            ],
        ),
    )

    actor_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    bot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    purpose: Mapped[str] = mapped_column(String(24), primary_key=True)
    revision: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    daily_limit: Mapped[int] = mapped_column(Integer)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AIAllowanceDayRow(Base):
    __tablename__ = "ai_allowance_days"
    __table_args__ = (
        CheckConstraint(
            "actor_id > 0 AND chat_id > 0 AND bot_id > 0", name="ck_day_scope"
        ),
        UniqueConstraint(
            "actor_id",
            "chat_id",
            "bot_id",
            "purpose",
            "utc_date",
            name="uq_allowance_day",
        ),
        UniqueConstraint("id", "purpose", name="uq_day_purpose"),
        CheckConstraint(
            "purpose IN ('classification','automated_drafting') AND (first_exhausted_at IS NULL)=(exhausted_limit IS NULL) AND exhausted_limit>=0",
            name="ck_day_exhaustion",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    actor_id: Mapped[int] = mapped_column(BigInteger)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    bot_id: Mapped[int] = mapped_column(BigInteger)
    purpose: Mapped[str] = mapped_column(String(24))
    utc_date: Mapped[date] = mapped_column(Date)
    first_exhausted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exhausted_limit: Mapped[int | None] = mapped_column(Integer)


class EmailAIAttemptRow(Base):
    __tablename__ = "email_ai_attempts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["day_id", "purpose"], ["ai_allowance_days.id", "ai_allowance_days.purpose"]
        ),
        ForeignKeyConstraint(
            ["run_id", "step_position"],
            ["workflow_step_runs.run_id", "workflow_step_runs.position"],
        ),
        ForeignKeyConstraint(
            ["classification_id", "source_id"],
            ["email_classifications.result_id", "email_classifications.source_id"],
        ),
        ForeignKeyConstraint(
            ["reply_operation_id", "source_id"],
            ["email_reply_operations.id", "email_reply_operations.source_id"],
        ),
        UniqueConstraint(
            "classification_id", "attempt_number", name="uq_attempt_classification"
        ),
        UniqueConstraint(
            "reply_operation_id", "attempt_number", name="uq_attempt_drafting"
        ),
        CheckConstraint(
            "attempt_number>0 AND (run_id IS NULL)=(step_position IS NULL) AND ((purpose='classification' AND classification_id IS NOT NULL AND reply_operation_id IS NULL) OR (purpose='automated_drafting' AND classification_id IS NULL AND reply_operation_id IS NOT NULL AND run_id IS NOT NULL))",
            name="ck_ai_origin",
        ),
        CheckConstraint(
            "state IN ('reserved','permitted','observed','unknown','released') AND (state='released' OR (intent_at IS NULL)=(state='reserved')) AND (settled_at IS NOT NULL)=(state IN ('observed','unknown','released')) AND intent_at>=reserved_at AND settled_at>=reserved_at AND settled_at>=intent_at AND input_tokens>=0 AND output_tokens>=0 AND total_tokens>=0 AND evidence_code ~ '^[a-z0-9_]+$'",
            name="ck_ai_evidence",
        ),
        Index("ix_allowance_usage", "day_id", "state"),
        Index("ix_ai_run", "run_id", "step_position"),
        Index(
            "ix_ai_unsettled",
            "reserved_at",
            "dispatch_id",
            postgresql_where=text("state IN ('reserved','permitted')"),
        ),
    )

    dispatch_id: Mapped[UUID] = mapped_column(primary_key=True)
    purpose: Mapped[str] = mapped_column(String(24))
    classification_id: Mapped[UUID | None]
    reply_operation_id: Mapped[UUID | None]
    attempt_number: Mapped[int] = mapped_column(Integer)
    day_id: Mapped[UUID]
    source_id: Mapped[UUID] = mapped_column(ForeignKey("email_message_sources.id"))
    run_id: Mapped[UUID | None]
    step_position: Mapped[int | None] = mapped_column(Integer)
    prompt_version_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("email_prompt_versions.id")
    )
    claim_token: Mapped[UUID]
    reserved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    intent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String(12))
    evidence_code: Mapped[str | None] = mapped_column(String(48))
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    total_tokens: Mapped[int | None] = mapped_column(BigInteger)
