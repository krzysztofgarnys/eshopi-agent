"""Scheduled execution attempt mappings and their mailbox batch dependency.

Import the referenced model groups so foreign keys resolve in isolation.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    SmallInteger,
    String,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

import eshopi_agent.persistence.email.monitoring_models  # noqa: F401
import eshopi_agent.persistence.tasks.models  # noqa: F401
from eshopi_agent.persistence.base import Base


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
    batch_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "mail_notification_batches.id", name="fk_execution_attempts_mail_batch"
        )
    )
    dispatch_token: Mapped[UUID] = mapped_column(Uuid(), unique=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(22))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider_reference: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(String(40))
