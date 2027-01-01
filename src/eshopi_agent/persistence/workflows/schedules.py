"""Own workflow schedule bindings and enforce grant generations."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import Exists, Select, and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql.elements import ColumnElement

from eshopi_agent.persistence.database import PostgresStore, database_now
from eshopi_agent.persistence.tasks.models import (
    GrantRow,
    OccurrenceRow,
    ReceiptRow,
    TaskRow,
)
from eshopi_agent.persistence.tasks.run_state import (
    hold_scheduled_task,
    stage_missed_local_time_gap,
)
from eshopi_agent.persistence.workflows.models import (
    WorkflowDefinitionRow,
    WorkflowRevisionRow,
    WorkflowRunRow,
    WorkflowScheduleApprovalRow,
    WorkflowScheduleBindingRow,
)
from eshopi_agent.persistence.workflows.runs import load_start_request
from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.shared.delivery import Reason
from eshopi_agent.shared.scheduling import StoredSchedule, first_slot
from eshopi_agent.shared.tasks import State
from eshopi_agent.workflows.manual import RUN_WORKFLOW, original_delivery, private_scope
from eshopi_agent.workflows.schedule import (
    PAUSE_WORKFLOW,
    SCHEDULE_WORKFLOW,
    WORKFLOW,
    ScheduleRequest,
    ScheduleVersion,
)
from eshopi_agent.workflows.skills import WORKFLOW_SKILLS, SkillRegistry

type ScheduleOutcome = Literal["saved", "denied", "unverified"]


@dataclass(frozen=True)
class LockedWorkflowSchedule:
    task: TaskRow
    grant: GrantRow
    binding: WorkflowScheduleBindingRow

    def hold_for_review(self, now: datetime, reason: str) -> None:
        hold_scheduled_task(self.task, self.grant, now, reason)

    def version(self) -> ScheduleVersion:
        return ScheduleVersion(
            task_id=self.task.id,
            generation=self.grant.id,
            active=self.binding.grant_id is not None,
        )


def _scoped_binding(scope: Scope) -> Select[tuple[WorkflowScheduleBindingRow]]:
    return (
        select(WorkflowScheduleBindingRow)
        .join(
            WorkflowDefinitionRow,
            WorkflowDefinitionRow.id == WorkflowScheduleBindingRow.definition_id,
        )
        .join(
            WorkflowRevisionRow,
            and_(
                WorkflowRevisionRow.id == WorkflowScheduleBindingRow.revision_id,
                WorkflowRevisionRow.definition_id == WorkflowDefinitionRow.id,
            ),
        )
        .where(
            WorkflowDefinitionRow.actor_id == scope.actor,
            WorkflowDefinitionRow.chat_id == scope.chat,
            WorkflowDefinitionRow.bot_id == scope.bot,
        )
    )


def workflow_scope_matches(scope: Scope) -> ColumnElement[bool]:
    """The enclosing query supplies the scheduler task and grant."""
    return and_(
        TaskRow.task_type == WORKFLOW,
        TaskRow.owner_id == scope.actor,
        TaskRow.state == State.ENABLED,
        GrantRow.action == RUN_WORKFLOW,
        GrantRow.actor_id == scope.actor,
        GrantRow.chat_id == scope.chat,
        GrantRow.bot_id == scope.bot,
        GrantRow.held_at.is_(None),
        _scoped_binding(scope)
        .where(
            WorkflowScheduleBindingRow.task_id == TaskRow.id,
            WorkflowScheduleBindingRow.grant_id == GrantRow.id,
        )
        .correlate(TaskRow, GrantRow)
        .exists(),
    )


def workflow_run_blocks_slot(
    task_id: UUID | InstrumentedAttribute[UUID],
    generation: UUID | InstrumentedAttribute[UUID],
) -> Exists:
    return (
        select(WorkflowRunRow.id)
        .where(
            WorkflowRunRow.schedule_task_id == task_id,
            or_(
                WorkflowRunRow.status.in_(
                    ("queued", "running", "waiting_retry", "reconciling")
                ),
                and_(
                    WorkflowRunRow.status == "review_required",
                    WorkflowRunRow.grant_id == generation,
                ),
            ),
        )
        .exists()
    )


def _same_grant_scope(task: TaskRow, grant: GrantRow, scope: Scope) -> bool:
    return (
        task.task_type == WORKFLOW
        and task.owner_id == scope.actor
        and grant.action == RUN_WORKFLOW
        and (grant.actor_id, grant.chat_id, grant.bot_id)
        == (scope.actor, scope.chat, scope.bot)
    )


async def active_workflow_binding(
    session: AsyncSession, scope: Scope, task: TaskRow, grant: GrantRow
) -> WorkflowScheduleBindingRow | None:
    if (
        not _same_grant_scope(task, grant, scope)
        or task.state != State.ENABLED
        or grant.held_at is not None
    ):
        return None
    return (
        await session.execute(
            _scoped_binding(scope).where(
                WorkflowScheduleBindingRow.task_id == task.id,
                WorkflowScheduleBindingRow.grant_id == grant.id,
            )
        )
    ).scalar_one_or_none()


async def lock_active_workflow_schedule(
    session: AsyncSession, scope: Scope, task_id: UUID, generation: UUID
) -> LockedWorkflowSchedule | None:
    task = await session.get(TaskRow, task_id, with_for_update=True)
    if task is None:
        return None
    grant = await session.get(GrantRow, task_id, with_for_update=True)
    if grant is None or grant.id != generation:
        return None
    binding = await active_workflow_binding(session, scope, task, grant)
    return LockedWorkflowSchedule(task, grant, binding) if binding is not None else None


async def _owned_schedule(
    session: AsyncSession, scope: Scope, task_id: UUID, *, lock: bool
) -> LockedWorkflowSchedule | None:
    task = await session.get(TaskRow, task_id, with_for_update=lock)
    grant = await session.get(GrantRow, task_id, with_for_update=lock)
    if task is None or grant is None or not _same_grant_scope(task, grant, scope):
        return None
    binding = await session.scalar(
        _scoped_binding(scope).where(WorkflowScheduleBindingRow.task_id == task_id)
    )
    if binding is None or binding.grant_id not in {None, grant.id}:
        return None
    if (binding.grant_id is None) != (task.state == State.PAUSED):
        return None
    return LockedWorkflowSchedule(task, grant, binding)


async def _cancel_generation(
    session: AsyncSession, current: LockedWorkflowSchedule, now: datetime
) -> None:
    # The task and grant are locked. The update takes the occurrence locks before the binding changes.
    await session.execute(
        update(OccurrenceRow)
        .where(
            OccurrenceRow.task_id == current.task.id,
            OccurrenceRow.task_type == WORKFLOW,
            OccurrenceRow.grant_id == current.grant.id,
            OccurrenceRow.status.in_(("ready", "claimed")),
        )
        .values(
            status="canceled",
            reason=Reason.GRANT_REVOKED,
            updated_at=now,
            claim_token=None,
            claim_until=None,
            ready_at=None,
        )
    )


async def _pause(
    session: AsyncSession, current: LockedWorkflowSchedule, now: datetime
) -> None:
    await _cancel_generation(session, current, now)
    hold_scheduled_task(current.task, current.grant, now, Reason.GRANT_REVOKED)
    current.task.state = State.PAUSED
    current.binding.grant_id = None
    current.binding.approved_actions = []


class PostgresWorkflowSchedules(PostgresStore):
    def __init__(self, url: URL, registry: SkillRegistry = WORKFLOW_SKILLS) -> None:
        super().__init__(url)
        self._registry = registry

    async def prepare_schedule(
        self, scope: Scope, slug: str, revision: int, cadence: StoredSchedule
    ) -> ScheduleRequest | None:
        if not private_scope(scope):
            return None
        async with self._session() as session:
            start = await load_start_request(
                session, scope, slug, revision, self._registry
            )
            if start is None:
                return None
            task_id = await session.scalar(
                select(WorkflowScheduleBindingRow.task_id).where(
                    WorkflowScheduleBindingRow.definition_id == start.definition_id
                )
            )
            if task_id is None:
                version = ScheduleVersion(task_id=None, generation=None, active=False)
            else:
                current = await _owned_schedule(session, scope, task_id, lock=False)
                if current is None:
                    return None
                version = current.version()
            return ScheduleRequest(
                slug=slug, start=start, cadence=cadence, current=version
            )

    async def prepare_pause(self, scope: Scope, slug: str) -> ScheduleRequest | None:
        if not private_scope(scope):
            return None
        async with self._session() as session:
            task_id = await session.scalar(
                _scoped_binding(scope)
                .with_only_columns(WorkflowScheduleBindingRow.task_id)
                .where(WorkflowDefinitionRow.slug == slug)
            )
            if task_id is None:
                return None
            current = await _owned_schedule(session, scope, task_id, lock=False)
            if current is None or current.binding.grant_id is None:
                return None
            return ScheduleRequest(slug=slug, current=current.version())

    async def apply(
        self, scope: Scope, delivery: str, operation: str, request: ScheduleRequest
    ) -> ScheduleOutcome:
        if not private_scope(scope) or not original_delivery(scope, delivery):
            return "denied"
        start = request.start
        cadence = request.cadence
        task_id = request.current.task_id
        if operation == SCHEDULE_WORKFLOW:
            if start is None or cadence is None or request.slug != start.slug:
                return "denied"
        elif (
            operation != PAUSE_WORKFLOW
            or start is not None
            or cadence is not None
            or task_id is None
        ):
            return "denied"

        staged: ScheduleVersion | None = None
        try:
            async with self._session.begin() as session:
                current = (
                    await _owned_schedule(session, scope, task_id, lock=True)
                    if task_id
                    else None
                )
                if task_id is not None:
                    if current is None or current.version() != request.current:
                        return "denied"
                    slug = await session.scalar(
                        select(WorkflowDefinitionRow.slug).where(
                            WorkflowDefinitionRow.id == current.binding.definition_id
                        )
                    )
                    if slug != request.slug:
                        return "denied"
                elif request.current.generation is not None or request.current.active:
                    return "denied"
                if start is not None:
                    verified = await load_start_request(
                        session, scope, start.slug, start.revision, self._registry
                    )
                    if verified != start or (
                        current is not None
                        and current.binding.definition_id != start.definition_id
                    ):
                        return "denied"
                    if (
                        current is None
                        and await session.scalar(
                            select(WorkflowScheduleBindingRow.task_id).where(
                                WorkflowScheduleBindingRow.definition_id
                                == start.definition_id
                            )
                        )
                        is not None
                    ):
                        return "denied"
                elif current is None or current.binding.grant_id is None:
                    return "denied"
                receipt = await session.scalar(
                    insert(ReceiptRow)
                    .values(delivery_key=delivery)
                    .on_conflict_do_nothing(index_elements=[ReceiptRow.delivery_key])
                    .returning(ReceiptRow.delivery_key)
                )
                if receipt is None:
                    return "denied"

                now = await database_now(session)
                if start is not None and cadence is not None:
                    staged = await _enable(
                        session, scope, request, current, now, delivery
                    )
                else:
                    assert current is not None
                    await _pause(session, current, now)
                    staged = current.version()
            return "saved"
        except ValueError:
            return "denied"
        except SQLAlchemyError:
            if staged is not None and staged.task_id is not None:
                try:
                    async with self._session() as verification:
                        saved = await _owned_schedule(
                            verification, scope, staged.task_id, lock=False
                        )
                        if (
                            saved is not None
                            and saved.version() == staged
                            and (
                                start is None
                                or saved.binding.revision_id == start.revision_id
                            )
                            and await verification.get(ReceiptRow, delivery) is not None
                        ):
                            return "saved"
                except SQLAlchemyError:
                    pass
            return "unverified"

    async def revoke(self, scope: Scope, task_id: UUID, generation: UUID) -> bool:
        """Revoke this generation for an already authorized operator operation."""
        if not private_scope(scope):
            return False
        async with self._session.begin() as session:
            current = await _owned_schedule(session, scope, task_id, lock=True)
            if current is None or current.binding.grant_id != generation:
                return False
            await _pause(session, current, await database_now(session))
            return True


async def _enable(
    session: AsyncSession,
    scope: Scope,
    request: ScheduleRequest,
    current: LockedWorkflowSchedule | None,
    now: datetime,
    delivery: str,
) -> ScheduleVersion:
    start, cadence = request.start, request.cadence
    assert start is not None and cadence is not None
    schedule = cadence.schedule()
    slot = first_slot(schedule, now)
    if current is None:
        task = TaskRow(
            id=uuid4(), owner_id=scope.actor, task_type=WORKFLOW, name=request.slug
        )
        grant = GrantRow(task_id=task.id)
        binding = WorkflowScheduleBindingRow(
            task_id=task.id, definition_id=start.definition_id
        )
        session.add(task)
    else:
        await _cancel_generation(session, current, now)
        task, grant, binding = current.task, current.grant, current.binding

    task.frequency = schedule.frequency
    task.interval_minutes = schedule.interval_minutes
    task.weekday = schedule.weekday
    task.local_time = schedule.local_time
    task.time_zone = schedule.time_zone
    task.state = State.ENABLED
    task.next_due_at = slot.next_due
    grant.id = uuid4()
    grant.actor_id, grant.chat_id, grant.bot_id = scope.actor, scope.chat, scope.bot
    grant.action = RUN_WORKFLOW
    grant.authorized_at = now
    grant.held_at = grant.hold_reason = None
    binding.revision_id = start.revision_id
    binding.grant_id = grant.id
    binding.approved_actions = [
        action.model_dump(mode="json") for action in start.actions
    ]
    # Keep the 017 approval in the existing receipt transaction before the live FK changes.
    approval = WorkflowScheduleApprovalRow(
        generation_id=grant.id,
        task_id=task.id,
        definition_id=start.definition_id,
        revision_id=start.revision_id,
        delivery_key=delivery,
        actor_id=scope.actor,
        chat_id=scope.chat,
        bot_id=scope.bot,
        effective_parameters={},
        approved_targets={},
        approved_purposes=[],
        approved_actions=binding.approved_actions,
        legacy_backfill=False,
        cadence={
            "frequency": task.frequency,
            "interval_minutes": task.interval_minutes,
            "weekday": task.weekday,
            "local_time": task.local_time.isoformat() if task.local_time else None,
        },
        timezone=task.time_zone,
    )
    session.add(approval)
    await session.flush([approval])
    if current is None:
        await session.flush()
        session.add_all((grant, binding))
    if slot.gap is not None:
        stage_missed_local_time_gap(session, task, grant, slot.gap, now)
    return ScheduleVersion(task_id=task.id, generation=grant.id, active=True)
