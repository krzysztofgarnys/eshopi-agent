"""Bot-side catalog, status and atomic one-run admission."""

from dataclasses import dataclass
from datetime import datetime
from itertools import chain, groupby
from typing import Literal, cast
from uuid import UUID, uuid4

from sqlalchemy import Select, Table, and_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.persistence.database import PostgresStore, database_now
from eshopi_agent.persistence.tasks.models import GrantRow, OccurrenceRow, ReceiptRow
from eshopi_agent.persistence.workflows.models import (
    WorkflowAttemptRow,
    WorkflowDefinitionRow,
    WorkflowRevisionRow,
    WorkflowRunRow,
    WorkflowScheduleBindingRow,
    WorkflowStepRow,
)
from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.workflows.definitions import WorkflowDefinition
from eshopi_agent.workflows.manual import (
    StartRequest,
    original_delivery,
    private_scope,
    review_actions,
)
from eshopi_agent.workflows.skills import WORKFLOW_SKILLS, SkillRegistry


@dataclass(frozen=True)
class Admission:
    outcome: Literal["verified", "denied", "unverified"]
    run_id: UUID | None = None
    created: bool = False


@dataclass(frozen=True)
class CatalogRevision:
    revision: int
    scheduled: bool
    paused: bool
    held: bool = False


@dataclass(frozen=True)
class CatalogWorkflow:
    slug: str
    revisions: tuple[CatalogRevision, ...]


@dataclass(frozen=True)
class AttemptStatus:
    number: int
    started_at: datetime
    finished_at: datetime | None
    outcome: str


@dataclass(frozen=True)
class StepStatus:
    step_id: str
    status: str
    attempt_count: int
    reason: str | None
    started_at: datetime | None
    finished_at: datetime | None
    attempts: tuple[AttemptStatus, ...]


@dataclass(frozen=True)
class RunStatus:
    run_id: UUID
    slug: str
    revision: int
    trigger: str
    status: str
    reason: str | None
    created_at: datetime
    started_at: datetime | None
    updated_at: datetime
    finished_at: datetime | None
    steps: tuple[StepStatus, ...]


def _revision_query(
    scope: Scope, slug: str, revision: int
) -> Select[tuple[WorkflowRevisionRow]]:
    return (
        select(WorkflowRevisionRow)
        .join(
            WorkflowDefinitionRow,
            WorkflowRevisionRow.definition_id == WorkflowDefinitionRow.id,
        )
        .where(
            WorkflowDefinitionRow.actor_id == scope.actor,
            WorkflowDefinitionRow.chat_id == scope.chat,
            WorkflowDefinitionRow.bot_id == scope.bot,
            WorkflowDefinitionRow.slug == slug,
            WorkflowRevisionRow.revision == revision,
        )
    )


class PostgresWorkflowRuns(PostgresStore):
    def __init__(self, url: URL, registry: SkillRegistry = WORKFLOW_SKILLS) -> None:
        super().__init__(url)
        self._registry = registry

    async def catalog(self, scope: Scope) -> tuple[CatalogWorkflow, ...]:
        if not private_scope(scope):
            return ()
        async with self._session() as session:
            rows = await session.execute(
                select(
                    WorkflowDefinitionRow.slug,
                    WorkflowRevisionRow.revision,
                    WorkflowScheduleBindingRow.revision_id == WorkflowRevisionRow.id,
                    WorkflowScheduleBindingRow.grant_id.is_(None),
                    GrantRow.held_at.is_not(None),
                )
                .join(
                    WorkflowRevisionRow,
                    WorkflowRevisionRow.definition_id == WorkflowDefinitionRow.id,
                )
                .outerjoin(
                    WorkflowScheduleBindingRow,
                    WorkflowScheduleBindingRow.definition_id
                    == WorkflowDefinitionRow.id,
                )
                .outerjoin(
                    GrantRow,
                    and_(
                        GrantRow.task_id == WorkflowScheduleBindingRow.task_id,
                        GrantRow.id == WorkflowScheduleBindingRow.grant_id,
                        GrantRow.actor_id == scope.actor,
                        GrantRow.chat_id == scope.chat,
                        GrantRow.bot_id == scope.bot,
                    ),
                )
                .where(
                    WorkflowDefinitionRow.actor_id == scope.actor,
                    WorkflowDefinitionRow.chat_id == scope.chat,
                    WorkflowDefinitionRow.bot_id == scope.bot,
                )
                .order_by(WorkflowDefinitionRow.slug, WorkflowRevisionRow.revision)
            )
            catalog: dict[str, list[CatalogRevision]] = {}
            for slug, revision, scheduled, paused, held in rows:
                catalog.setdefault(slug, []).append(
                    CatalogRevision(
                        revision,
                        scheduled is True,
                        scheduled is True and paused,
                        scheduled is True and held,
                    )
                )
        return tuple(
            CatalogWorkflow(slug, tuple(revisions))
            for slug, revisions in catalog.items()
        )

    async def prepare(
        self, scope: Scope, slug: str, revision: int
    ) -> StartRequest | None:
        if not private_scope(scope):
            return None
        async with self._session() as session:
            return await load_start_request(
                session, scope, slug, revision, self._registry
            )

    async def admit(
        self, scope: Scope, delivery: str, request: StartRequest
    ) -> Admission:
        if not private_scope(scope) or not original_delivery(scope, delivery):
            return Admission("denied")
        try:
            async with self._session.begin() as session:
                row = (
                    await session.execute(
                        _revision_query(scope, request.slug, request.revision).where(
                            WorkflowRevisionRow.id == request.revision_id,
                            WorkflowRevisionRow.definition_id == request.definition_id,
                        )
                    )
                ).scalar_one_or_none()
                if row is None:
                    return Admission("denied")
                receipt = (
                    await session.execute(
                        insert(ReceiptRow)
                        .values(delivery_key=delivery)
                        .on_conflict_do_nothing(
                            index_elements=[ReceiptRow.delivery_key]
                        )
                        .returning(ReceiptRow.delivery_key)
                    )
                ).scalar_one_or_none()
                if receipt is None:
                    existing = await _matching_run(session, scope, delivery, request)
                    return (
                        Admission("verified", existing)
                        if existing
                        else Admission("denied")
                    )

                # A duplicate may retrieve history even when a contract is no longer available.
                # Only a new admission must recompile its approved action set.
                definition = WorkflowDefinition.model_validate(row.definition)
                if review_actions(definition, self._registry) != request.actions:
                    raise _AdmissionDenied
                run_id = uuid4()
                now = await database_now(session)
                await session.execute(
                    insert(cast(Table, WorkflowRunRow.__table__)).values(
                        id=run_id,
                        actor_id=scope.actor,
                        chat_id=scope.chat,
                        bot_id=scope.bot,
                        definition_id=row.definition_id,
                        revision_id=row.id,
                        trigger_kind="manual",
                        manual_delivery_key=delivery,
                        approved_actions=request.model_dump(mode="json")["actions"],
                        status="queued",
                        created_at=now,
                        updated_at=now,
                    )
                )
                await _insert_steps(session, run_id, definition, now)
                return Admission("verified", run_id, created=True)
        except (_AdmissionDenied, KeyError, ValueError):
            return Admission("denied")
        except SQLAlchemyError:
            try:
                async with self._session() as verification:
                    existing = await _matching_run(
                        verification, scope, delivery, request
                    )
            except SQLAlchemyError:
                existing = None
            return (
                Admission("verified", existing) if existing else Admission("unverified")
            )

    async def status(self, scope: Scope, run_id: UUID) -> RunStatus | None:
        if not private_scope(scope):
            return None
        async with self._session() as session:
            rows = (
                await session.execute(
                    select(
                        WorkflowRunRow.id,
                        WorkflowDefinitionRow.slug,
                        WorkflowRevisionRow.revision,
                        WorkflowRunRow.trigger_kind,
                        WorkflowRunRow.status.label("run_status"),
                        WorkflowRunRow.safe_reason.label("run_reason"),
                        WorkflowRunRow.created_at,
                        WorkflowRunRow.started_at.label("run_started"),
                        WorkflowRunRow.updated_at,
                        WorkflowRunRow.finished_at.label("run_finished"),
                        WorkflowStepRow.position,
                        WorkflowStepRow.step_id,
                        WorkflowStepRow.status.label("step_status"),
                        WorkflowStepRow.attempt_count,
                        WorkflowStepRow.safe_reason.label("step_reason"),
                        WorkflowStepRow.started_at.label("step_started"),
                        WorkflowStepRow.finished_at.label("step_finished"),
                        WorkflowAttemptRow.number,
                        WorkflowAttemptRow.outcome,
                        WorkflowAttemptRow.started_at.label("attempt_started"),
                        WorkflowAttemptRow.finished_at.label("attempt_finished"),
                    )
                    .select_from(WorkflowRunRow)
                    .join(
                        WorkflowDefinitionRow,
                        WorkflowDefinitionRow.id == WorkflowRunRow.definition_id,
                    )
                    .join(
                        WorkflowRevisionRow,
                        WorkflowRevisionRow.id == WorkflowRunRow.revision_id,
                    )
                    .join(WorkflowStepRow, WorkflowStepRow.run_id == WorkflowRunRow.id)
                    .outerjoin(
                        WorkflowAttemptRow,
                        and_(
                            WorkflowAttemptRow.run_id == WorkflowRunRow.id,
                            WorkflowAttemptRow.position == WorkflowStepRow.position,
                        ),
                    )
                    .where(
                        WorkflowRunRow.id == run_id,
                        WorkflowRunRow.actor_id == scope.actor,
                        WorkflowRunRow.chat_id == scope.chat,
                        WorkflowRunRow.bot_id == scope.bot,
                    )
                    .order_by(WorkflowStepRow.position, WorkflowAttemptRow.number)
                )
            ).all()
        if not rows:
            return None
        run = rows[0]
        steps = []
        for _, history in groupby(rows, key=lambda row: row.position):
            step = next(history)
            attempts = tuple(
                AttemptStatus(
                    row.number, row.attempt_started, row.attempt_finished, row.outcome
                )
                for row in chain((step,), history)
                if row.number is not None
            )
            steps.append(
                StepStatus(
                    step.step_id,
                    step.step_status,
                    step.attempt_count,
                    step.step_reason,
                    step.step_started,
                    step.step_finished,
                    attempts,
                )
            )
        return RunStatus(
            run_id,
            run.slug,
            run.revision,
            run.trigger_kind,
            run.run_status,
            run.run_reason,
            run.created_at,
            run.run_started,
            run.updated_at,
            run.run_finished,
            tuple(steps),
        )


async def load_start_request(
    session: AsyncSession,
    scope: Scope,
    slug: str,
    revision: int,
    registry: SkillRegistry,
) -> StartRequest | None:
    row = (
        await session.execute(_revision_query(scope, slug, revision))
    ).scalar_one_or_none()
    if row is None:
        return None
    try:
        definition = WorkflowDefinition.model_validate(row.definition)
        actions = review_actions(definition, registry)
    except (KeyError, ValueError):
        return None
    return StartRequest(
        definition_id=row.definition_id,
        revision_id=row.id,
        slug=slug,
        revision=revision,
        actions=actions,
    )


async def enqueue_workflow_occurrence(
    session: AsyncSession,
    scope: Scope,
    binding: WorkflowScheduleBindingRow,
    occurrence: OccurrenceRow,
    now: datetime,
    registry: SkillRegistry,
) -> UUID | None:
    revision = await session.get(WorkflowRevisionRow, binding.revision_id)
    if revision is None:
        return None
    try:
        definition = WorkflowDefinition.model_validate(revision.definition)
        actions = review_actions(definition, registry)
    except (KeyError, ValueError):
        return None
    if [
        action.model_dump(mode="json") for action in actions
    ] != binding.approved_actions:
        return None
    run_id = uuid4()
    await session.execute(
        insert(cast(Table, WorkflowRunRow.__table__)).values(
            id=run_id,
            actor_id=scope.actor,
            chat_id=scope.chat,
            bot_id=scope.bot,
            definition_id=binding.definition_id,
            revision_id=revision.id,
            trigger_kind="scheduled",
            occurrence_id=occurrence.id,
            schedule_task_id=occurrence.task_id,
            grant_id=occurrence.grant_id,
            approved_actions=binding.approved_actions,
            status="queued",
            created_at=now,
            updated_at=now,
        )
    )
    await _insert_steps(session, run_id, definition, now)
    return run_id


async def _insert_steps(
    session: AsyncSession, run_id: UUID, definition: WorkflowDefinition, now: datetime
) -> None:
    await session.execute(
        insert(cast(Table, WorkflowStepRow.__table__)),
        [
            {
                "run_id": run_id,
                "position": position,
                "step_id": step.id,
                "skill_id": step.skill,
                "contract_version": step.contract_version,
                "status": "ready" if position == 1 else "pending",
                "ready_at": now if position == 1 else None,
                "attempt_count": 0,
                "created_at": now,
                "updated_at": now,
            }
            for position, step in enumerate(definition.steps, start=1)
        ],
    )


class _AdmissionDenied(Exception):
    """Abort the transaction without claiming the delivery receipt."""


async def _matching_run(
    session: AsyncSession, scope: Scope, delivery: str, request: StartRequest
) -> UUID | None:
    return (
        await session.execute(
            select(WorkflowRunRow.id)
            .join(
                ReceiptRow,
                ReceiptRow.delivery_key == WorkflowRunRow.manual_delivery_key,
            )
            .join(
                WorkflowRevisionRow,
                WorkflowRevisionRow.id == WorkflowRunRow.revision_id,
            )
            .join(
                WorkflowDefinitionRow,
                WorkflowDefinitionRow.id == WorkflowRunRow.definition_id,
            )
            .where(
                ReceiptRow.delivery_key == delivery,
                WorkflowRunRow.trigger_kind == "manual",
                WorkflowRunRow.actor_id == scope.actor,
                WorkflowRunRow.chat_id == scope.chat,
                WorkflowRunRow.bot_id == scope.bot,
                WorkflowRunRow.definition_id == request.definition_id,
                WorkflowRunRow.revision_id == request.revision_id,
                WorkflowDefinitionRow.slug == request.slug,
                WorkflowRevisionRow.revision == request.revision,
                WorkflowRunRow.approved_actions
                == request.model_dump(mode="json")["actions"],
            )
        )
    ).scalar_one_or_none()
