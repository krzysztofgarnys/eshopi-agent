"""Mailbox cursor, notification batch, classification, and recovery mappings.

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
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

import eshopi_agent.persistence.email.processing_models  # noqa: F401
import eshopi_agent.persistence.prompts.models  # noqa: F401
import eshopi_agent.persistence.tasks.models  # noqa: F401
from eshopi_agent.persistence.base import Base


class MailboxSyncRow(Base):
    __tablename__ = "mailbox_sync_state"
    __table_args__ = (
        CheckConstraint(
            "mailbox = 'INBOX' AND revision > 0 "
            "AND uidvalidity BETWEEN 1 AND 4294967295 AND scanned_through BETWEEN 0 AND 4294967295 "
            "AND (observed_uidvalidity IS NULL OR observed_uidvalidity BETWEEN 1 AND 4294967295) "
            "AND (reset_uidvalidity IS NULL OR "
            "(observed_uidvalidity IS NOT NULL AND reset_uidvalidity = observed_uidvalidity))",
            name="ck_mailbox_sync_cursor",
        ),
    )

    task_id: Mapped[UUID] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True
    )
    account_id: Mapped[UUID] = mapped_column(ForeignKey("email_accounts.id"))
    mailbox: Mapped[str] = mapped_column(String(8))
    uidvalidity: Mapped[int] = mapped_column(BigInteger)
    scanned_through: Mapped[int] = mapped_column(BigInteger)
    revision: Mapped[int] = mapped_column(BigInteger)
    observed_uidvalidity: Mapped[int | None] = mapped_column(BigInteger)
    reset_uidvalidity: Mapped[int | None] = mapped_column(BigInteger)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MailBatchRow(Base):
    __tablename__ = "mail_notification_batches"
    __table_args__ = (
        CheckConstraint(
            "uidvalidity BETWEEN 1 AND 4294967295 AND scan_from BETWEEN 1 AND scan_through "
            "AND scan_through <= 4294967295 AND scan_through - scan_from < 256 "
            "AND message_count BETWEEN 1 AND scan_through - scan_from + 1 "
            "AND attempt_count BETWEEN 0 AND 3 AND ((attempt_count = 0) = (first_dispatch_at IS NULL))",
            name="ck_mail_batch_bounds",
        ),
        CheckConstraint(
            "status IN ('pending', 'dispatching', 'delivered', 'failed', 'canceled', 'uncertain') "
            "AND ((status IN ('pending','dispatching')) = (pending_uids IS NOT NULL)) "
            "AND (pending_uids IS NULL OR cardinality(pending_uids) = message_count) "
            "AND ((status IN ('failed','canceled','uncertain')) = (reason IS NOT NULL)) "
            "AND (status NOT IN ('dispatching','delivered','uncertain') OR attempt_count > 0) "
            "AND (ready_at IS NULL OR status = 'pending')",
            name="ck_mail_batch_status",
        ),
        Index(
            "ix_mail_batches_active_task",
            "task_id",
            unique=True,
            postgresql_where=text("status IN ('pending','dispatching')"),
        ),
        Index(
            "ix_mail_batches_dispatching_account",
            "account_id",
            postgresql_where=text("status = 'dispatching'"),
        ),
        Index(
            "ix_mail_batches_deferred_classification",
            "task_id",
            "classification_grant_id",
            "uidvalidity",
            "scan_from",
            postgresql_where=text(
                "status = 'delivered' AND classification_grant_id IS NOT NULL"
            ),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    task_id: Mapped[UUID] = mapped_column(Uuid)
    account_id: Mapped[UUID] = mapped_column(ForeignKey("email_accounts.id"))
    originating_occurrence_id: Mapped[UUID] = mapped_column(
        ForeignKey("scheduled_occurrences.id"), unique=True
    )
    classification_grant_id: Mapped[UUID | None] = mapped_column(Uuid)
    uidvalidity: Mapped[int] = mapped_column(BigInteger)
    scan_from: Mapped[int] = mapped_column(BigInteger)
    scan_through: Mapped[int] = mapped_column(BigInteger)
    message_count: Mapped[int] = mapped_column(SmallInteger)
    pending_uids: Mapped[list[int] | None] = mapped_column(ARRAY(BigInteger))
    status: Mapped[str] = mapped_column(String(16))
    first_dispatch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(SmallInteger)
    reason: Mapped[str | None] = mapped_column(String(40))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class EmailClassificationRow(Base):
    __tablename__ = "email_classifications"
    __table_args__ = (
        UniqueConstraint(
            "task_id",
            "account_id",
            "uidvalidity",
            "uid",
            name="uq_legacy_classification",
        ),
        UniqueConstraint("result_id", "source_id", name="uq_classification_source"),
        ForeignKeyConstraint(
            ["source_id", "account_id", "uidvalidity", "uid"],
            [
                "email_message_sources.id",
                "email_message_sources.account_id",
                "email_message_sources.uidvalidity",
                "email_message_sources.uid",
            ],
            name="fk_classification_source",
        ),
        ForeignKeyConstraint(
            ["processing_batch_id", "source_id"],
            ["email_processing_items.batch_id", "email_processing_items.source_id"],
            name="fk_classification_item",
        ),
        CheckConstraint(
            "(task_id IS NOT NULL AND batch_id IS NOT NULL AND processing_batch_id IS NULL) OR (task_id IS NULL AND batch_id IS NULL AND processing_batch_id IS NOT NULL)",
            name="ck_classification_origin",
        ),
        Index(
            "uq_classification_canonical",
            "source_id",
            unique=True,
            postgresql_where=text("canonical"),
        ),
        Index("ix_email_classifications_batch", "batch_id"),
        Index(
            "ix_email_classifications_expiry",
            "summary_expires_at",
            postgresql_where=text("summary IS NOT NULL"),
        ),
    )
    result_id: Mapped[UUID] = mapped_column(
        primary_key=True, server_default=text("gen_random_uuid()")
    )
    source_id: Mapped[UUID] = mapped_column(server_default=FetchedValue())
    processing_batch_id: Mapped[UUID | None]
    canonical: Mapped[bool] = mapped_column(server_default=text("true"))
    task_id: Mapped[UUID | None]
    account_id: Mapped[UUID] = mapped_column(ForeignKey("email_accounts.id"))
    uidvalidity: Mapped[int] = mapped_column(BigInteger)
    uid: Mapped[int] = mapped_column(BigInteger)
    batch_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("mail_notification_batches.id")
    )
    status: Mapped[str] = mapped_column(String(16))
    category: Mapped[str | None] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(40))
    summary: Mapped[str | None] = mapped_column(String(240))
    summary_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(Integer)
    first_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_token: Mapped[UUID | None] = mapped_column(Uuid)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    model_id: Mapped[str | None] = mapped_column(String(128))
    model_duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    prompt_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("email_prompt_versions.id")
    )


class RecoveryEpisodeRow(Base):
    __tablename__ = "email_recovery_episodes"
    __table_args__ = (
        CheckConstraint(
            "account_generation > 0 AND actor_id > 0 AND bot_id > 0 AND chat_id > 0",
            name="ck_email_recovery_scope",
        ),
        CheckConstraint(
            "operation IN ('imap', 'classification') AND "
            "(operation = 'imap') = (occurrence_id IS NOT NULL)",
            name="ck_email_recovery_operation",
        ),
        CheckConstraint(
            "state IN ('active', 'recovered', 'stopped') AND "
            "(state = 'active') = (next_retry_at IS NOT NULL) AND "
            "(state = 'active') = (closed_at IS NULL) AND "
            "(state = 'recovered') = (recovered_at IS NOT NULL) AND "
            "(recovered_at IS NULL OR recovered_at = closed_at) AND "
            "first_failed_at <= last_failed_at AND "
            "(closed_at IS NULL OR closed_at >= last_failed_at) AND "
            "failure_count >= 0 AND retry_count >= 0 AND "
            "(state = 'stopped' OR failure_count > 0)",
            name="ck_email_recovery_state",
        ),
        CheckConstraint(
            "(claim_token IS NULL) = (lease_until IS NULL) AND "
            "(claim_token IS NULL OR (state = 'active' AND operation = 'classification'))",
            name="ck_email_recovery_claim",
        ),
        Index(
            "uq_email_recovery_active",
            "task_id",
            "operation",
            unique=True,
            postgresql_where=text("state = 'active'"),
        ),
        Index(
            "ix_email_recovery_due",
            "actor_id",
            "bot_id",
            "next_retry_at",
            postgresql_where=text("state = 'active' AND operation = 'classification'"),
        ),
        Index("ix_email_recovery_binding", "task_id", "grant_id", "operation"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    occurrence_id: Mapped[UUID | None]
    task_id: Mapped[UUID]
    account_id: Mapped[UUID]
    grant_id: Mapped[UUID]
    account_generation: Mapped[int] = mapped_column(BigInteger)
    actor_id: Mapped[int] = mapped_column(BigInteger)
    bot_id: Mapped[int] = mapped_column(BigInteger)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    operation: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(12))
    safe_reason: Mapped[str] = mapped_column(String(40))
    failure_count: Mapped[int] = mapped_column(BigInteger)
    retry_count: Mapped[int] = mapped_column(BigInteger)
    first_failed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_failed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    recovered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_token: Mapped[UUID | None]
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
