"""Durable batch membership, case audit and shared delivery fences."""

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
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

import eshopi_agent.persistence.email.mailbox_models  # noqa: F401
import eshopi_agent.persistence.workflows.models  # noqa: F401
from eshopi_agent.persistence.base import Base


class EmailProcessingBatchRow(Base):
    __tablename__ = "email_processing_batches"
    __table_args__ = (
        ForeignKeyConstraint(
            ["account_id", "folder"],
            ["mailbox_folder_sync.account_id", "mailbox_folder_sync.folder"],
        ),
        CheckConstraint(
            "actor_id > 0 AND chat_id > 0 AND bot_id > 0", name="ck_batch_scope"
        ),
        UniqueConstraint("run_id", "producing_step", name="uq_batch_producer"),
        UniqueConstraint("id", "purpose", name="uq_batch_purpose"),
        ForeignKeyConstraint(
            ["run_id", "producing_step"],
            ["workflow_step_runs.run_id", "workflow_step_runs.position"],
        ),
        CheckConstraint(
            "selection_limit BETWEEN 1 AND 100 AND ((purpose='classification' AND stage IN ('fetched','classified')) OR (purpose='drafting' AND selection_limit<=50 AND stage IN ('candidates','prepared')) OR (purpose='overdue' AND stage='overdue'))",
            name="ck_processing_selection",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID]
    producing_step: Mapped[int] = mapped_column(Integer)
    account_id: Mapped[UUID]
    folder: Mapped[str] = mapped_column(String(5))
    actor_id: Mapped[int] = mapped_column(BigInteger)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    bot_id: Mapped[int] = mapped_column(BigInteger)
    grant_generation: Mapped[UUID] = mapped_column(
        ForeignKey("email_mailbox_grants.id")
    )
    purpose: Mapped[str] = mapped_column(String(24))
    stage: Mapped[str] = mapped_column(String(20))
    selected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    selection_limit: Mapped[int] = mapped_column(Integer)


class EmailProcessingItemRow(Base):
    __tablename__ = "email_processing_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["batch_id", "purpose"],
            ["email_processing_batches.id", "email_processing_batches.purpose"],
        ),
        UniqueConstraint("batch_id", "ordinal", name="uq_item_ordinal"),
        CheckConstraint(
            "ordinal BETWEEN 1 AND 100 AND (claim_token IS NULL)=(lease_until IS NULL) AND ((purpose='overdue' AND threshold_key BETWEEN 1 AND 8760) OR (purpose<>'overdue' AND threshold_key=0)) AND jsonb_typeof(stage_evidence)='object' AND octet_length(stage_evidence::text)<=4096 AND disposition IN ('pending','claimed','deferred','completed','skipped','held','failed','unavailable','expired','uncertain')",
            name="ck_item_evidence",
        ),
        Index(
            "uq_item_claim",
            "source_id",
            "purpose",
            "threshold_key",
            unique=True,
            postgresql_where=text("claim_token IS NOT NULL"),
        ),
        Index(
            "ix_item_due",
            "ready_at",
            "batch_id",
            postgresql_where=text("ready_at IS NOT NULL"),
        ),
    )

    batch_id: Mapped[UUID] = mapped_column(primary_key=True)
    source_id: Mapped[UUID] = mapped_column(
        ForeignKey("email_message_sources.id"), primary_key=True
    )
    ordinal: Mapped[int] = mapped_column(Integer)
    disposition: Mapped[str] = mapped_column(String(24))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_token: Mapped[UUID | None]
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    purpose: Mapped[str] = mapped_column(String(24))
    threshold_key: Mapped[int] = mapped_column(Integer)
    stage_evidence: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)


class EmailCaseEventRow(Base):
    __tablename__ = "email_case_events"
    __table_args__ = (
        CheckConstraint(
            "actor_id > 0 AND chat_id > 0 AND bot_id > 0", name="ck_case_scope"
        ),
        UniqueConstraint("delivery_key", name="uq_case_receipt"),
        CheckConstraint(
            "revision>0 AND previous_state IN ('open','resolved') AND state IN ('open','resolved') AND previous_state<>state",
            name="ck_case_transition",
        ),
    )

    source_id: Mapped[UUID] = mapped_column(
        ForeignKey("email_message_sources.id"), primary_key=True
    )
    revision: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    previous_state: Mapped[str] = mapped_column(String(12))
    state: Mapped[str] = mapped_column(String(12))
    actor_id: Mapped[int] = mapped_column(BigInteger)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    bot_id: Mapped[int] = mapped_column(BigInteger)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    delivery_key: Mapped[str] = mapped_column(
        String(71), ForeignKey("mutation_receipts.delivery_key")
    )


class EmailNoticeItemRow(Base):
    __tablename__ = "email_notice_items"
    __table_args__ = (
        CheckConstraint(
            "actor_id > 0 AND chat_id > 0 AND bot_id > 0", name="ck_notice_scope"
        ),
        ForeignKeyConstraint(
            ["run_id", "producer_position"],
            ["workflow_step_runs.run_id", "workflow_step_runs.position"],
        ),
        ForeignKeyConstraint(
            ["run_id", "consumer_position"],
            ["workflow_step_runs.run_id", "workflow_step_runs.position"],
        ),
        ForeignKeyConstraint(
            ["classification_id", "source_id"],
            ["email_classifications.result_id", "email_classifications.source_id"],
        ),
        ForeignKeyConstraint(
            ["draft_id", "source_id"],
            ["email_reply_drafts.id", "email_reply_drafts.source_id"],
        ),
        CheckConstraint(
            "destination=chat_id AND ((legacy_batch_id IS NOT NULL AND purpose='classification' AND num_nonnulls(run_id,producer_position,consumer_position)=0) OR (legacy_batch_id IS NULL AND num_nonnulls(run_id,producer_position,consumer_position)=3))",
            name="ck_notice_origin",
        ),
        CheckConstraint(
            "(purpose='classification' AND discriminator='attention' AND classification_id IS NOT NULL AND draft_id IS NULL AND draft_revision IS NULL) OR (purpose='draft_ready' AND draft_id IS NOT NULL AND draft_revision IS NOT NULL AND draft_revision>0 AND discriminator=draft_id::text || '/' || draft_revision::text AND classification_id IS NULL) OR (purpose='overdue' AND discriminator ~ '^[1-9][0-9]{0,3}$' AND num_nonnulls(classification_id,draft_id,draft_revision)=0)",
            name="ck_notice_result",
        ),
        CheckConstraint(
            "state IN ('pending','claimed','dispatching','delivered','failed','uncertain','suppressed') AND (claim_token IS NULL)=(lease_until IS NULL) AND (state NOT IN ('dispatching','uncertain','delivered') OR (group_token IS NOT NULL AND intent_at IS NOT NULL))",
            name="ck_notice_lifecycle",
        ),
        Index(
            "ix_notice_recovery",
            "state",
            "ready_at",
            postgresql_where=text(
                "state IN ('pending','claimed','dispatching','uncertain')"
            ),
        ),
        Index("ix_notice_authority", "grant_generation", "state"),
    )

    actor_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    bot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source_id: Mapped[UUID] = mapped_column(
        ForeignKey("email_message_sources.id"), primary_key=True
    )
    purpose: Mapped[str] = mapped_column(String(24), primary_key=True)
    discriminator: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[UUID | None]
    producer_position: Mapped[int | None] = mapped_column(Integer)
    consumer_position: Mapped[int | None] = mapped_column(Integer)
    legacy_batch_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("mail_notification_batches.id")
    )
    grant_generation: Mapped[UUID]
    destination: Mapped[int] = mapped_column(BigInteger)
    classification_id: Mapped[UUID | None]
    draft_id: Mapped[UUID | None]
    draft_revision: Mapped[int | None] = mapped_column(BigInteger)
    group_token: Mapped[UUID | None]
    claim_token: Mapped[UUID | None]
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    intent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String(16))
    delivery_reference: Mapped[str | None] = mapped_column(String(128))
    reason: Mapped[str | None] = mapped_column(String(48))
