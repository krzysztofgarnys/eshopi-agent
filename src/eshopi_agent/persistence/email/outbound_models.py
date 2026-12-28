"""Outbound email job, attempt, and temporary payload mappings.

Import the referenced model groups so foreign keys resolve in isolation.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

import eshopi_agent.persistence.email.reply_models  # noqa: F401
from eshopi_agent.persistence.base import Base


class OutboundJobRow(Base):
    __tablename__ = "outbound_email_jobs"
    __table_args__ = (
        Index(
            "ix_outbound_eligible",
            "eligible_until",
            "id",
            postgresql_where=text("state IN ('queued','claimed')"),
        ),
        Index(
            "ix_outbound_lease",
            "lease_until",
            "id",
            postgresql_where=text("state IN ('claimed','permitted')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    receipt_key: Mapped[str] = mapped_column(
        ForeignKey("mutation_receipts.delivery_key"), unique=True
    )
    actor_id: Mapped[int] = mapped_column(BigInteger)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    bot_id: Mapped[int] = mapped_column(BigInteger)
    account_id: Mapped[UUID] = mapped_column(ForeignKey("email_accounts.id"))
    account_generation: Mapped[int] = mapped_column(BigInteger)
    profile_revision: Mapped[int] = mapped_column(BigInteger)
    credential_revision: Mapped[int] = mapped_column(BigInteger)
    state: Mapped[str] = mapped_column(String(12))
    safe_reason: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    eligible_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_token: Mapped[UUID | None]
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reply_draft_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("email_reply_drafts.id"), unique=True
    )


class OutboundPayloadRow(Base):
    __tablename__ = "outbound_email_payloads"

    job_id: Mapped[UUID] = mapped_column(
        ForeignKey("outbound_email_jobs.id"), primary_key=True
    )
    from_address: Mapped[str] = mapped_column(String(254))
    recipients: Mapped[list[str]] = mapped_column(ARRAY(String(254)))
    subject: Mapped[str] = mapped_column(String(512))
    body: Mapped[str] = mapped_column(Text)
    in_reply_to: Mapped[str | None] = mapped_column(Text)
    references: Mapped[list[str] | None] = mapped_column(ARRAY(Text))


class OutboundAttemptRow(Base):
    __tablename__ = "outbound_email_attempts"
    __table_args__ = (
        Index(
            "uq_outbound_data_permit",
            "job_id",
            unique=True,
            postgresql_where=text("data_permitted_at IS NOT NULL"),
        ),
    )

    job_id: Mapped[UUID] = mapped_column(
        ForeignKey("outbound_email_jobs.id"), primary_key=True
    )
    attempt_number: Mapped[int] = mapped_column(primary_key=True)
    claim_token: Mapped[UUID] = mapped_column(unique=True)
    phase: Mapped[str] = mapped_column(String(12))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    data_permitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    safe_reason: Mapped[str | None] = mapped_column(String(40))
