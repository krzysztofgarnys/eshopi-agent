"""Stored email reply scope and metadata.

Import the referenced model groups so foreign keys resolve in isolation.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    FetchedValue,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

import eshopi_agent.persistence.email.processing_models  # noqa: F401
import eshopi_agent.persistence.prompts.models  # noqa: F401
import eshopi_agent.persistence.tasks.models  # noqa: F401
from eshopi_agent.persistence.base import Base

MAILBOX_SCOPE = (
    "actor_id",
    "chat_id",
    "bot_id",
    "account_id",
    "account_generation",
    "mailbox",
)


class ReplyScopeColumns:
    actor_id: Mapped[int] = mapped_column(BigInteger)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    bot_id: Mapped[int] = mapped_column(BigInteger)
    account_id: Mapped[UUID]
    account_generation: Mapped[int] = mapped_column(BigInteger)
    mailbox: Mapped[str] = mapped_column(String(5), default="INBOX")


class ReplySourceColumns(ReplyScopeColumns):
    task_id: Mapped[UUID | None]
    monitor_grant_id: Mapped[UUID | None]
    mailbox_grant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("email_mailbox_grants.id")
    )


def reply_origin(kind: str) -> tuple[CheckConstraint, ForeignKeyConstraint]:
    return (
        CheckConstraint(
            "(task_id IS NOT NULL AND monitor_grant_id IS NOT NULL AND mailbox_grant_id IS NULL) OR (task_id IS NULL AND monitor_grant_id IS NULL AND mailbox_grant_id IS NOT NULL)",
            name=f"ck_{kind}_authority",
        ),
        ForeignKeyConstraint(
            ["source_id", "account_id", "uidvalidity", "uid"],
            [
                "email_message_sources.id",
                "email_message_sources.account_id",
                "email_message_sources.uidvalidity",
                "email_message_sources.uid",
            ],
            name=f"fk_{kind}_source",
        ),
    )


class ReplyAIGrantRow(ReplyScopeColumns, Base):
    __tablename__ = "email_reply_ai_grants"
    __table_args__ = (
        Index(
            "uq_email_reply_ai_active",
            *MAILBOX_SCOPE,
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    activated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReplyOperationRow(ReplySourceColumns, Base):
    __tablename__ = "email_reply_operations"
    source_id: Mapped[UUID | None] = mapped_column(server_default=FetchedValue())
    __table_args__ = (
        *reply_origin("operation"),
        CheckConstraint(
            "(receipt_key IS NULL)<>(batch_id IS NULL) AND (source_id IS NULL)=(kind='discover') AND (batch_id IS NULL OR kind='draft')",
            name="ck_operation_request",
        ),
        ForeignKeyConstraint(
            ["batch_id", "source_id"],
            ["email_processing_items.batch_id", "email_processing_items.source_id"],
            name="fk_operation_item",
        ),
        UniqueConstraint("batch_id", "source_id", name="uq_operation_item"),
        UniqueConstraint("id", "source_id", name="uq_operation_source"),
        Index(
            "ix_email_reply_operation_claim",
            "created_at",
            "id",
            postgresql_where=text("state IN ('queued','claimed')"),
        ),
        Index(
            "ix_email_reply_operation_lease",
            "lease_until",
            postgresql_where=text("state = 'claimed'"),
        ),
        Index(
            "uq_email_reply_operation_active",
            *MAILBOX_SCOPE,
            "uidvalidity",
            "uid",
            unique=True,
            postgresql_where=text(
                "state IN ('queued','claimed') AND kind <> 'discover'"
            ),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    batch_id: Mapped[UUID | None]
    receipt_key: Mapped[str | None] = mapped_column(
        String(71), ForeignKey("mutation_receipts.delivery_key"), unique=True
    )
    kind: Mapped[str] = mapped_column(String(10))
    state: Mapped[str] = mapped_column(String(10))
    reply_ai_grant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("email_reply_ai_grants.id")
    )
    uidvalidity: Mapped[int | None] = mapped_column(BigInteger)
    uid: Mapped[int | None] = mapped_column(BigInteger)
    draft_id: Mapped[UUID | None]
    draft_revision: Mapped[int | None] = mapped_column(BigInteger)
    result_draft_revision: Mapped[int | None] = mapped_column(BigInteger)
    safe_reason: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    eligible_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_token: Mapped[UUID | None]
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    model_dispatched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    model_id: Mapped[str | None] = mapped_column(String(128))
    model_duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    prompt_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("email_prompt_versions.id")
    )


class ReplyOperationInputRow(Base):
    __tablename__ = "email_reply_operation_inputs"

    operation_id: Mapped[UUID] = mapped_column(
        ForeignKey("email_reply_operations.id"), primary_key=True
    )
    language: Mapped[str | None] = mapped_column(String(2))
    facts: Mapped[list[str]] = mapped_column(ARRAY(Text))
    instructions: Mapped[str] = mapped_column(Text)


class ReplyReferenceRow(ReplySourceColumns, Base):
    __tablename__ = "email_reply_message_refs"
    source_id: Mapped[UUID] = mapped_column(server_default=FetchedValue())
    __table_args__ = (
        *reply_origin("reference"),
        UniqueConstraint("operation_id", "uid"),
        Index("ix_email_reply_reference_expiry", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    operation_id: Mapped[UUID] = mapped_column(ForeignKey("email_reply_operations.id"))
    uidvalidity: Mapped[int] = mapped_column(BigInteger)
    uid: Mapped[int] = mapped_column(BigInteger)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    subject: Mapped[str] = mapped_column(String(160))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReplyDraftRow(ReplySourceColumns, Base):
    __tablename__ = "email_reply_drafts"
    source_id: Mapped[UUID] = mapped_column(server_default=FetchedValue())
    __table_args__ = (
        *reply_origin("draft"),
        UniqueConstraint("id", "source_id", name="uq_draft_source"),
        Index(
            "uq_email_reply_open_draft",
            *MAILBOX_SCOPE,
            "uidvalidity",
            "uid",
            unique=True,
            postgresql_where=text("state = 'open'"),
        ),
        Index(
            "ix_email_reply_draft_expiry",
            "expires_at",
            postgresql_where=text("state = 'open'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    reply_ai_grant_id: Mapped[UUID] = mapped_column(
        ForeignKey("email_reply_ai_grants.id")
    )
    uidvalidity: Mapped[int] = mapped_column(BigInteger)
    uid: Mapped[int] = mapped_column(BigInteger)
    revision: Mapped[int] = mapped_column(BigInteger)
    state: Mapped[str] = mapped_column(String(10))
    safe_reason: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DraftFeedbackRow(Base):
    __tablename__ = "email_draft_feedback"
    __table_args__ = (
        CheckConstraint(
            "draft_revision > 0 AND rating IN ('positive', 'negative')",
            name="ck_email_draft_feedback_rating",
        ),
        CheckConstraint(
            "(reason IS NULL OR (rating = 'negative' AND comment IS NULL "
            "AND reason IN ('factual_issue', 'missing_context', 'tone_or_wording'))) "
            "AND (comment IS NULL OR (rating = 'negative' "
            "AND length(btrim(comment)) BETWEEN 1 AND 400 AND comment = btrim(comment)))",
            name="ck_email_draft_feedback_detail",
        ),
    )

    draft_id: Mapped[UUID] = mapped_column(
        ForeignKey("email_reply_drafts.id"), primary_key=True
    )
    draft_revision: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    rating: Mapped[str] = mapped_column(String(8))
    reason: Mapped[str | None] = mapped_column(String(16))
    comment: Mapped[str | None] = mapped_column(String(400), deferred=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReplyDraftPayloadRow(Base):
    __tablename__ = "email_reply_draft_payloads"

    draft_id: Mapped[UUID] = mapped_column(
        ForeignKey("email_reply_drafts.id"), primary_key=True
    )
    body: Mapped[str] = mapped_column(Text)
    recipient: Mapped[str | None] = mapped_column(String(254))
    subject: Mapped[str | None] = mapped_column(Text)
    in_reply_to: Mapped[str | None] = mapped_column(Text)
    references: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    courtesy_spans: Mapped[list[int] | None] = mapped_column(ARRAY(BigInteger))


def source_columns(row: ReplySourceColumns) -> dict[str, object]:
    return {
        "actor_id": row.actor_id,
        "chat_id": row.chat_id,
        "bot_id": row.bot_id,
        "account_id": row.account_id,
        "account_generation": row.account_generation,
        "mailbox": row.mailbox,
        "task_id": row.task_id,
        "monitor_grant_id": row.monitor_grant_id,
    }
