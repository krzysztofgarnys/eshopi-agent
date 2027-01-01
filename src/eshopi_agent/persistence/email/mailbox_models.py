"""Stable mailbox authorization, scan continuity and message identity."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

import eshopi_agent.persistence.email.account_models  # noqa: F401
from eshopi_agent.persistence.base import Base


class EmailMailboxGrantRow(Base):
    __tablename__ = "email_mailbox_grants"
    __table_args__ = (
        CheckConstraint(
            "actor_id > 0 AND chat_id > 0 AND bot_id > 0", name="ck_mail_grant_scope"
        ),
        CheckConstraint(
            "folder='INBOX' AND account_generation>0 AND action IN ('read','classify','attention_summary') AND revoked_at>=activated_at",
            name="ck_mail_grant_authority",
        ),
        Index(
            "uq_mail_grant_live",
            "actor_id",
            "chat_id",
            "bot_id",
            "account_id",
            "account_generation",
            "folder",
            "action",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    actor_id: Mapped[int] = mapped_column(BigInteger)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    bot_id: Mapped[int] = mapped_column(BigInteger)
    account_id: Mapped[UUID] = mapped_column(ForeignKey("email_accounts.id"))
    account_generation: Mapped[int] = mapped_column(BigInteger)
    folder: Mapped[str] = mapped_column(String(5))
    action: Mapped[str] = mapped_column(String(24))
    activated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MailboxFolderSyncRow(Base):
    __tablename__ = "mailbox_folder_sync"
    __table_args__ = (
        CheckConstraint(
            "folder='INBOX' AND uidvalidity BETWEEN 1 AND 4294967295 AND scanned_through BETWEEN 0 AND 4294967295 AND (uidvalidity IS NOT NULL OR scanned_through=0) AND revision>=0 AND writer_epoch>=0 AND observed_uidvalidity BETWEEN 1 AND 4294967295 AND (reset_uidvalidity IS NULL OR (observed_uidvalidity IS NOT NULL AND observed_uidvalidity=reset_uidvalidity))",
            name="ck_folder_cursor",
        ),
        CheckConstraint(
            "continuity_state IN ('new','verified','held') AND (continuity_state<>'held' OR (continuity_reason IS NOT NULL AND length(continuity_reason)>0)) AND (continuity_state<>'verified' OR uidvalidity IS NOT NULL)",
            name="ck_folder_continuity",
        ),
        CheckConstraint(
            "num_nonnulls(writer_type,writer_id,authorization_generation) IN (0,3) AND writer_type IN ('monitor','schedule','manual') AND authorization_generation>0 AND (scan_claim_token IS NULL)=(scan_deadline IS NULL) AND (scan_claim_token IS NULL OR writer_id IS NOT NULL)",
            name="ck_folder_writer",
        ),
    )

    account_id: Mapped[UUID] = mapped_column(
        ForeignKey("email_accounts.id"), primary_key=True
    )
    folder: Mapped[str] = mapped_column(String(5), primary_key=True)
    uidvalidity: Mapped[int | None] = mapped_column(BigInteger)
    scanned_through: Mapped[int] = mapped_column(BigInteger)
    revision: Mapped[int] = mapped_column(BigInteger)
    observed_uidvalidity: Mapped[int | None] = mapped_column(BigInteger)
    reset_uidvalidity: Mapped[int | None] = mapped_column(BigInteger)
    continuity_state: Mapped[str] = mapped_column(String(16))
    continuity_reason: Mapped[str | None] = mapped_column(String(48))
    writer_type: Mapped[str | None] = mapped_column(String(10))
    writer_id: Mapped[UUID | None]
    authorization_generation: Mapped[int | None] = mapped_column(BigInteger)
    writer_epoch: Mapped[int] = mapped_column(BigInteger)
    scan_claim_token: Mapped[UUID | None]
    scan_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EmailMessageSourceRow(Base):
    __tablename__ = "email_message_sources"
    __table_args__ = (
        ForeignKeyConstraint(
            ["account_id", "folder"],
            ["mailbox_folder_sync.account_id", "mailbox_folder_sync.folder"],
        ),
        UniqueConstraint(
            "account_id", "folder", "uidvalidity", "uid", name="uq_source_identity"
        ),
        UniqueConstraint("id", "account_id", "folder", name="uq_source_folder"),
        UniqueConstraint(
            "id", "account_id", "uidvalidity", "uid", name="uq_source_uid"
        ),
        ForeignKeyConstraint(
            ["parent_source_id", "account_id", "folder"],
            [
                "email_message_sources.id",
                "email_message_sources.account_id",
                "email_message_sources.folder",
            ],
        ),
        CheckConstraint(
            "uidvalidity BETWEEN 1 AND 4294967295 AND uid BETWEEN 1 AND 4294967295 AND case_state IN ('open','resolved') AND case_revision>=0 AND parent_source_id<>id AND disposition IN ('pending','deferred','classified','held','unavailable','expired','handled','discovered','unclassified')",
            name="ck_source_identity",
        ),
        Index(
            "ix_source_selection",
            "account_id",
            "folder",
            "received_at",
            "uidvalidity",
            "uid",
            postgresql_where=text("case_state='open'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    account_id: Mapped[UUID]
    folder: Mapped[str] = mapped_column(String(5))
    uidvalidity: Mapped[int] = mapped_column(BigInteger)
    uid: Mapped[int] = mapped_column(BigInteger)
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    case_state: Mapped[str] = mapped_column(String(12), server_default=text("'open'"))
    case_revision: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    disposition: Mapped[str] = mapped_column(String(24))
    parent_source_id: Mapped[UUID | None]


class EmailCoverageIntervalRow(Base):
    __tablename__ = "email_coverage_intervals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["account_id", "folder"],
            ["mailbox_folder_sync.account_id", "mailbox_folder_sync.folder"],
        ),
        CheckConstraint(
            "uidvalidity BETWEEN 1 AND 4294967295 AND ((period_start IS NULL AND coverage_state='unknown') OR (period_start IS NOT NULL AND isfinite(period_start) AND period_start<period_end)) AND isfinite(period_end) AND length(scan_evidence)>0 AND (coverage_state='complete' OR (coverage_state='unknown' AND reason IS NOT NULL AND length(reason)>0))",
            name="ck_coverage_interval",
        ),
        Index(
            "ix_coverage_period", "account_id", "folder", "period_start", "period_end"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    account_id: Mapped[UUID]
    folder: Mapped[str] = mapped_column(String(5))
    uidvalidity: Mapped[int | None] = mapped_column(BigInteger)
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    scan_evidence: Mapped[str] = mapped_column(String(48))
    coverage_state: Mapped[str] = mapped_column(String(12))
    reason: Mapped[str | None] = mapped_column(String(48))
