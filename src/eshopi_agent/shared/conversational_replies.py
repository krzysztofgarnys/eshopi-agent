"""Stored scopes, displayed references and one-post result notices."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from eshopi_agent.shared.rows import Base

CONVERSATIONAL_REPLIES_ENABLED = "ESHOPI_CONVERSATIONAL_REPLIES_ENABLED"
SCOPE_CHECK = "actor_id > 0 AND chat_id > 0 AND bot_id > 0"


class ConversationScope:
    actor_id: Mapped[int] = mapped_column(BigInteger)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    bot_id: Mapped[int] = mapped_column(BigInteger)


class ConversationContextRow(ConversationScope, Base):
    __tablename__ = "conversation_contexts"
    __table_args__ = (
        CheckConstraint(SCOPE_CHECK, name="ck_conversation_context_scope"),
        CheckConstraint(
            "locale IN ('en','pl') AND revision > 0",
            name="ck_conversation_context_state",
        ),
        Index("ix_conversation_context_expiry", "expires_at"),
    )

    actor_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    bot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    focus: Mapped[dict[str, object] | None] = mapped_column(JSONB(none_as_null=True))
    clarification: Mapped[str | None] = mapped_column(String(12))
    locale: Mapped[str] = mapped_column(String(2))
    revision: Mapped[int] = mapped_column(BigInteger)
    update_id: Mapped[int] = mapped_column(BigInteger)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ConversationViewRow(ConversationScope, Base):
    __tablename__ = "conversation_views"
    __table_args__ = (
        CheckConstraint(SCOPE_CHECK, name="ck_conversation_view_scope"),
        CheckConstraint(
            "message_id IS NULL OR message_id > 0", name="ck_conversation_view_message"
        ),
        CheckConstraint(
            'jsonb_typeof("references") = \'array\' AND jsonb_array_length("references") <= 10',
            name="ck_conversation_view_references",
        ),
        CheckConstraint(
            "jsonb_typeof(actions) = 'array' AND jsonb_array_length(actions) <= 14",
            name="ck_conversation_view_actions",
        ),
        UniqueConstraint(
            "actor_id",
            "chat_id",
            "bot_id",
            "message_id",
            name="uq_conversation_view_message",
        ),
        Index("ix_conversation_view_expiry", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    references: Mapped[list[dict[str, object]]] = mapped_column(JSONB)
    actions: Mapped[list[dict[str, object]]] = mapped_column(JSONB)
    locale: Mapped[str] = mapped_column(String(2))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ResultNotificationRow(ConversationScope, Base):
    __tablename__ = "result_notifications"
    __table_args__ = (
        CheckConstraint(SCOPE_CHECK, name="ck_result_notification_scope"),
        CheckConstraint(
            "source_kind IN ('reply_operation','reply_delivery','recovery_ongoing','recovery_success') "
            "AND locale IN ('en','pl')",
            name="ck_result_notification_source",
        ),
        CheckConstraint(
            "state IN ('pending','claimed','dispatching','delivered','failed','uncertain')",
            name="ck_result_notification_state",
        ),
        CheckConstraint(
            "(claim_token IS NULL) = (lease_until IS NULL) AND (claim_token IS NOT NULL) = (state IN ('claimed','dispatching'))",
            name="ck_result_notification_claim",
        ),
        UniqueConstraint(
            "source_kind", "source_id", name="uq_result_notification_source"
        ),
        Index(
            "ix_result_notification_work",
            "actor_id",
            "bot_id",
            "created_at",
            postgresql_where=text("state IN ('pending','claimed','dispatching')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    source_kind: Mapped[str] = mapped_column(String(16))
    source_id: Mapped[UUID]
    locale: Mapped[str] = mapped_column(String(2))
    state: Mapped[str] = mapped_column(String(12))
    claim_token: Mapped[UUID | None]
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dispatch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    view_id: Mapped[UUID | None]
    safe_reason: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
