"""SQLAlchemy mappings for prompt versions, evaluation runs, and activation history."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from eshopi_agent.persistence.base import Base


class PromptVersionRow(Base):
    __tablename__ = "email_prompt_versions"
    __table_args__ = (UniqueConstraint("capability", "version"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    capability: Mapped[str] = mapped_column(String(14))
    version: Mapped[str] = mapped_column(String(64))
    instructions: Mapped[str] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class EvaluationRunRow(Base):
    __tablename__ = "email_prompt_evaluation_runs"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(Text)
    capability: Mapped[str] = mapped_column(String(14))
    version_id: Mapped[int] = mapped_column(ForeignKey("email_prompt_versions.id"))
    dataset_revision_id: Mapped[str] = mapped_column(String(71))
    check_revision: Mapped[str] = mapped_column(String(64))
    judge_prompt_revision_id: Mapped[str | None] = mapped_column(String(71))
    model: Mapped[str] = mapped_column(String(128))
    judge_model: Mapped[str | None] = mapped_column(String(128))
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String(10))
    results: Mapped[list[dict[str, object]]] = mapped_column(JSONB)


class PromptActivationRow(Base):
    __tablename__ = "email_prompt_activations"
    __table_args__ = (
        Index("ix_email_prompt_activation_latest", "capability", text("id DESC")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    capability: Mapped[str] = mapped_column(String(14))
    previous_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("email_prompt_versions.id")
    )
    version_id: Mapped[int] = mapped_column(ForeignKey("email_prompt_versions.id"))
    action: Mapped[str] = mapped_column(String(8))
    actor: Mapped[str] = mapped_column(Text)
    transition_recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    baseline_run_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("email_prompt_evaluation_runs.id")
    )
    candidate_run_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("email_prompt_evaluation_runs.id")
    )


class ImprovementRow(Base):
    __tablename__ = "email_prompt_improvements"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(Text)
    capability: Mapped[str] = mapped_column(String(14))
    operation: Mapped[str] = mapped_column(Text, server_default="improve")
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    baseline_id: Mapped[int | None] = mapped_column(
        ForeignKey("email_prompt_versions.id")
    )
    activation_id: Mapped[int | None] = mapped_column(
        ForeignKey("email_prompt_activations.id")
    )
    candidate_id: Mapped[int | None] = mapped_column(
        ForeignKey("email_prompt_versions.id"), unique=True
    )
    baseline_run_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("email_prompt_evaluation_runs.id"), unique=True
    )
    candidate_run_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("email_prompt_evaluation_runs.id"), unique=True
    )
    stage: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(Text)
