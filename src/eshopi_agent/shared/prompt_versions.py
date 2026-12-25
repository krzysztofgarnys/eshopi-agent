"""Persistence for versioned email prompts and operator evaluation evidence."""

from collections.abc import Callable
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from eshopi_agent.shared.database import PostgresStore
from eshopi_agent.shared.rows import Base, PromptVersionRow

type Capability = Literal["classification", "reply"]
BASELINE = "baseline-v1"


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


async def selected_prompt(
    session: AsyncSession, capability: Capability, pinned_id: int | None
) -> PromptVersionRow | None:
    if pinned_id is None:
        pinned_id = (
            await session.execute(
                text(
                    "SELECT version_id FROM email_prompt_active WHERE capability = :capability"
                ),
                {"capability": capability},
            )
        ).scalar_one_or_none()
    if pinned_id is None:
        return None
    result = await session.execute(
        select(PromptVersionRow).where(
            PromptVersionRow.id == pinned_id, PromptVersionRow.capability == capability
        )
    )
    return result.scalar_one_or_none()


async def require_owner(session: AsyncSession) -> str:
    actor = await session.scalar(
        text("""
        SELECT current_user::text FROM pg_class
        WHERE oid = to_regclass('email_prompt_versions')
          AND relowner = current_user::regrole
    """)
    )
    if not isinstance(actor, str):
        raise ValueError("The deployment database owner is required.")
    return actor


async def current_activation(
    session: AsyncSession, capability: Capability
) -> PromptActivationRow:
    row = await session.scalar(
        select(PromptActivationRow)
        .where(PromptActivationRow.capability == capability)
        .order_by(PromptActivationRow.id.desc())
        .limit(1)
    )
    if row is None:
        raise ValueError("The active prompt version is unavailable.")
    return row


async def named_version(
    session: AsyncSession, capability: Capability, version: str
) -> PromptVersionRow:
    row = await session.scalar(
        select(PromptVersionRow).where(
            PromptVersionRow.capability == capability,
            PromptVersionRow.version == version,
        )
    )
    if row is None:
        raise ValueError("The prompt version is unavailable.")
    return row


async def report_pair(
    session: AsyncSession, baseline_id: UUID, candidate_id: UUID
) -> tuple[EvaluationRunRow, EvaluationRunRow]:
    baseline = await session.get(EvaluationRunRow, baseline_id)
    candidate = await session.get(EvaluationRunRow, candidate_id)
    if baseline is None or candidate is None:
        raise ValueError("An evaluation report is unavailable.")
    return baseline, candidate


class PromptStore(PostgresStore):
    async def authorize(self) -> None:
        async with self._session() as session:
            await require_owner(session)

    async def inventory(self, capability: Capability) -> dict[str, object]:
        async with self._session() as session:
            await require_owner(session)
            active = await current_activation(session, capability)
            versions = await session.execute(
                select(PromptVersionRow.id, PromptVersionRow.version)
                .where(PromptVersionRow.capability == capability)
                .order_by(PromptVersionRow.id)
            )
            labels = {row.id: row.version for row in versions}
            return {
                "versions": list(labels.values()),
                "active_version": labels[active.version_id],
                "activation_id": active.id,
            }

    async def register(
        self, capability: Capability, version: str, instructions: str
    ) -> None:
        async with self._session.begin() as session:
            actor = await require_owner(session)
            session.add(
                PromptVersionRow(
                    capability=capability,
                    version=version,
                    instructions=instructions,
                    actor=actor,
                )
            )

    async def begin_run(
        self,
        capability: Capability,
        version: str,
        dataset_id: str,
        checks: str,
        judge_id: str | None,
        model: str,
        judge_model: str | None,
    ) -> tuple[UUID, str]:
        async with self._session.begin() as session:
            actor = await require_owner(session)
            prompt = await named_version(session, capability, version)
            id_ = uuid4()
            session.add(
                EvaluationRunRow(
                    id=id_,
                    actor=actor,
                    capability=capability,
                    version_id=prompt.id,
                    dataset_revision_id=dataset_id,
                    check_revision=checks,
                    judge_prompt_revision_id=judge_id,
                    model=model,
                    judge_model=judge_model,
                    state="running",
                    results=[],
                )
            )
            return id_, prompt.instructions

    async def finish_run(
        self, id_: UUID, results: list[dict[str, object]], complete: bool
    ) -> None:
        async with self._session.begin() as session:
            actor = await require_owner(session)
            row = await session.get(EvaluationRunRow, id_, with_for_update=True)
            if row is None or row.state != "running" or row.actor != actor:
                raise ValueError("The evaluation run cannot be finalized.")
            row.results = results
            row.state = "complete" if complete else "incomplete"
            row.finished_at = await session.scalar(select(func.clock_timestamp()))

    async def reports(
        self, baseline_id: UUID, candidate_id: UUID
    ) -> tuple[EvaluationRunRow, EvaluationRunRow]:
        async with self._session() as session:
            await require_owner(session)
            return await report_pair(session, baseline_id, candidate_id)

    async def transition(
        self,
        capability: Capability,
        expected: int,
        *,
        restore_version: str | None = None,
        evidence: tuple[UUID, UUID] | None = None,
        verify: Callable[[EvaluationRunRow, EvaluationRunRow], None] | None = None,
    ) -> dict[str, object]:
        async with self._session.begin() as session:
            actor = await require_owner(session)
            seed = await session.scalar(
                select(PromptVersionRow.id)
                .where(
                    PromptVersionRow.capability == capability,
                    PromptVersionRow.version == BASELINE,
                )
                .with_for_update()
            )
            if seed is None:
                raise ValueError("The baseline lock is unavailable.")
            current = await current_activation(session, capability)
            if current.id != expected:
                raise ValueError(
                    "The active prompt changed. Refresh the activation ID."
                )
            source_id = candidate_id = None
            if restore_version is not None and evidence is None:
                target = await named_version(session, capability, restore_version)
                previous = await session.scalar(
                    select(PromptActivationRow.id)
                    .where(
                        PromptActivationRow.capability == capability,
                        PromptActivationRow.version_id == target.id,
                    )
                    .limit(1)
                )
                if previous is None:
                    raise ValueError(
                        "The prompt version has never been active for this capability."
                    )
                action = "restore"
            elif (
                evidence is not None and verify is not None and restore_version is None
            ):
                source_id, candidate_id = evidence
                baseline, candidate = await report_pair(
                    session, source_id, candidate_id
                )
                candidate_version = await session.get(
                    PromptVersionRow, candidate.version_id
                )
                if (
                    baseline.capability != capability
                    or candidate.capability != capability
                    or baseline.version_id != current.version_id
                    or candidate_version is None
                    or candidate_version.capability != capability
                ):
                    raise ValueError(
                        "The reports do not match the current capability and baseline."
                    )
                verify(baseline, candidate)
                target = candidate_version
                action = "activate"
            else:
                raise ValueError(
                    "A valid explicit activation or restoration is required."
                )
            if target.id == current.version_id:
                return {
                    "changed": False,
                    "activation_id": current.id,
                    "version": target.version,
                }
            row = PromptActivationRow(
                capability=capability,
                previous_version_id=current.version_id,
                version_id=target.id,
                action=action,
                actor=actor,
                baseline_run_id=source_id,
                candidate_run_id=candidate_id,
            )
            session.add(row)
            await session.flush()
            return {
                "changed": True,
                "activation_id": row.id,
                "version": target.version,
                "transition_recorded_at": row.transition_recorded_at.isoformat(),
            }
