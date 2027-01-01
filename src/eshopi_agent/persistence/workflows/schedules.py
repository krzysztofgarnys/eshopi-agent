"""Own workflow schedule bindings and enforce grant generations."""

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import Exists, Select, and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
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
from eshopi_agent.persistence.workflows.runs import load_start_request, schedule_cadence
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
    schedule_id,
)
from eshopi_agent.workflows.skills import WORKFLOW_SKILLS, SkillRegistry

RETIRE_WORKFLOW = "retire_workflow"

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
            held=self.grant.held_at is not None,
            singleton=self.binding.singleton,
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
        self,
        scope: Scope,
        slug: str,
        revision: int,
        cadence: StoredSchedule,
        assignments: list[str] | None = None,
        task_id: UUID | None = None,
    ) -> ScheduleRequest | None:
        if not private_scope(scope):
            return None
        async with self._session() as session:
            start = await load_start_request(
                session,
                scope,
                slug,
                revision,
                self._registry,
                assignments,
                recurring=True,
                calendar_zone=cadence.time_zone,
            )
            if start is None:
                return None
            if task_id is None and not start.parameterized:
                task_id = await session.scalar(
                    select(WorkflowScheduleBindingRow.task_id).where(
                        WorkflowScheduleBindingRow.definition_id == start.definition_id,
                        WorkflowScheduleBindingRow.singleton,
                    )
                )
            if task_id is None:
                version = ScheduleVersion(
                    task_id=None,
                    generation=None,
                    active=False,
                    singleton=not start.parameterized,
                )
            else:
                current = await _owned_schedule(session, scope, task_id, lock=False)
                if (
                    current is None
                    or current.binding.definition_id != start.definition_id
                ):
                    return None
                version = current.version()
            return ScheduleRequest(
                slug=slug,
                start=start,
                cadence=cadence,
                current=version,
                proposed_task_id=uuid4() if task_id is None else None,
            )

    async def schedule_ids(self, scope: Scope, slug: str) -> tuple[UUID, ...]:
        if not private_scope(scope):
            return ()
        async with self._session() as session:
            return tuple(
                await session.scalars(
                    _scoped_binding(scope)
                    .with_only_columns(WorkflowScheduleBindingRow.task_id)
                    .where(WorkflowDefinitionRow.slug == slug)
                    .order_by(WorkflowScheduleBindingRow.task_id)
                )
            )

    async def prepare_pause(self, scope: Scope, slug: str) -> ScheduleRequest | None:
        if not private_scope(scope):
            return None
        if slug.startswith("schedule:"):
            try:
                task_id = schedule_id(slug)
            except ValueError:
                return None
        else:
            matches = await self.schedule_ids(scope, slug)
            if len(matches) != 1:
                return None
            task_id = matches[0]
        async with self._session() as session:
            current = await _owned_schedule(session, scope, task_id, lock=False)
            if current is None or current.binding.grant_id is None:
                return None
            definition = await session.get(
                WorkflowDefinitionRow, current.binding.definition_id
            )
            if definition is None:
                return None
            return ScheduleRequest(slug=definition.slug, current=current.version())

    async def retire(
        self, scope: Scope, delivery: str, request: ScheduleRequest
    ) -> ScheduleOutcome:
        """Trusted operator retirement. Never exposed as a generic task command."""
        return await self.apply(scope, delivery, RETIRE_WORKFLOW, request)

    async def apply(
        self,
        scope: Scope,
        delivery: str,
        operation: str,
        request: ScheduleRequest,
        *,
        preview_fingerprint: str = "",
    ) -> ScheduleOutcome:
        if not private_scope(scope) or not original_delivery(scope, delivery):
            return "denied"
        start, cadence = request.start, request.cadence
        version = request.current
        task_id = version.task_id or request.proposed_task_id
        if task_id is None or (version.task_id and request.proposed_task_id):
            return "denied"
        if operation == SCHEDULE_WORKFLOW:
            if start is None or cadence is None or start.slug != request.slug:
                return "denied"
        elif (
            operation not in (PAUSE_WORKFLOW, RETIRE_WORKFLOW)
            or start
            or cadence
            or version.task_id is None
        ):
            return "denied"
        fingerprint = sha256(
            (preview_fingerprint + request.model_dump_json()).encode()
        ).hexdigest()
        generation = uuid4() if start else version.generation
        receipt = insert(ReceiptRow).values(
            delivery_key=delivery,
            actor_id=scope.actor,
            chat_id=scope.chat,
            bot_id=scope.bot,
            operation=operation,
            task_id=task_id,
            original_generation=version.generation,
            resulting_generation=generation,
            outcome="saved",
            preview_fingerprint=fingerprint,
        )
        try:
            async with self._session.begin() as session:
                # The Bot can insert but never update receipts. Reserve the complete result
                # first and roll it back with any failed authorization or mutation.
                key = await session.scalar(
                    receipt.on_conflict_do_nothing(
                        index_elements=[ReceiptRow.delivery_key]
                    ).returning(ReceiptRow.delivery_key)
                )
                if key is None:
                    # Preserve the 017 singleton confirmation response.
                    if version.singleton and start and not start.parameterized:
                        return "denied"
                    return (
                        "saved"
                        if await _matches_receipt(
                            session,
                            scope,
                            delivery,
                            operation,
                            task_id,
                            version.generation,
                            fingerprint,
                        )
                        else "denied"
                    )
                current = None
                if version.task_id:
                    current = await _owned_schedule(session, scope, task_id, lock=True)
                    if current is None or current.version() != version:
                        raise ValueError("Stale schedule")
                    slug = await session.scalar(
                        select(WorkflowDefinitionRow.slug).where(
                            WorkflowDefinitionRow.id == current.binding.definition_id
                        )
                    )
                    if request.slug != slug:
                        raise ValueError("Wrong definition")
                elif (
                    version.generation is not None
                    or version.active
                    or version.held
                    or not start
                    or version.singleton == start.parameterized
                    or await session.scalar(
                        select(WorkflowScheduleApprovalRow.task_id).where(
                            WorkflowScheduleApprovalRow.task_id == task_id
                        )
                    )
                    is not None
                ):
                    raise ValueError("Invalid creation")
                if start and cadence and generation:
                    verified = await load_start_request(
                        session,
                        scope,
                        start.slug,
                        start.revision,
                        self._registry,
                        pinned=start.effective_parameters,
                        recurring=True,
                        calendar_zone=cadence.time_zone,
                    )
                    if verified != start or (
                        current and current.binding.definition_id != start.definition_id
                    ):
                        raise ValueError("Invalid approval")
                    await _enable(
                        session,
                        scope,
                        request,
                        current,
                        await database_now(session),
                        delivery,
                        task_id,
                        generation,
                    )
                elif current:
                    if operation == PAUSE_WORKFLOW and current.binding.grant_id is None:
                        raise ValueError("Already paused")
                    await _pause(session, current, await database_now(session))
                    if operation == RETIRE_WORKFLOW:
                        await session.flush()
                        if not await session.scalar(
                            select(
                                func.retire_paused_binding(
                                    task_id,
                                    current.grant.id,
                                    scope.actor,
                                    scope.chat,
                                    scope.bot,
                                )
                            )
                        ):
                            raise ValueError("Retirement denied")
                        await session.delete(current.task)
                else:
                    raise ValueError("Invalid schedule")
            return "saved"
        except (ValueError, IntegrityError):
            return "denied"
        except SQLAlchemyError:
            try:
                async with self._session() as verification:
                    if await _matches_receipt(
                        verification,
                        scope,
                        delivery,
                        operation,
                        task_id,
                        version.generation,
                        fingerprint,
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


async def _matches_receipt(
    session: AsyncSession,
    scope: Scope,
    delivery: str,
    operation: str,
    task_id: UUID,
    original_generation: UUID | None,
    fingerprint: str,
) -> bool:
    actual = await session.get(ReceiptRow, delivery)
    return (
        actual is not None
        and actual.actor_id == scope.actor
        and actual.chat_id == scope.chat
        and actual.bot_id == scope.bot
        and actual.operation == operation
        and actual.task_id == task_id
        and actual.original_generation == original_generation
        and actual.preview_fingerprint == fingerprint
        and actual.outcome == "saved"
        and actual.resulting_generation is not None
    )


async def _enable(
    session: AsyncSession,
    scope: Scope,
    request: ScheduleRequest,
    current: LockedWorkflowSchedule | None,
    now: datetime,
    delivery: str,
    task_id: UUID,
    generation: UUID,
) -> None:
    start, cadence = request.start, request.cadence
    assert start is not None and cadence is not None
    schedule = cadence.schedule()
    slot = first_slot(schedule, now)
    if current is None:
        task = TaskRow(
            id=task_id, owner_id=scope.actor, task_type=WORKFLOW, name=request.slug
        )
        grant = GrantRow(task_id=task.id)
        binding = WorkflowScheduleBindingRow(
            task_id=task.id,
            definition_id=start.definition_id,
            singleton=request.current.singleton,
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
    grant.id = generation
    grant.actor_id, grant.chat_id, grant.bot_id = scope.actor, scope.chat, scope.bot
    grant.action = RUN_WORKFLOW
    grant.authorized_at = now
    grant.held_at = grant.hold_reason = None
    binding.revision_id = start.revision_id
    binding.grant_id = grant.id
    binding.approved_actions = [
        action.model_dump(mode="json") for action in start.actions
    ]
    # Insert the immutable generation before changing the live composite FK.
    approval = WorkflowScheduleApprovalRow(
        generation_id=grant.id,
        task_id=task.id,
        definition_id=start.definition_id,
        revision_id=start.revision_id,
        delivery_key=delivery,
        actor_id=scope.actor,
        chat_id=scope.chat,
        bot_id=scope.bot,
        effective_parameters=start.effective_parameters,
        approved_targets=start.approved_targets,
        # A selector's budget purpose is not recurring authorization.
        approved_purposes=[*start.recurring_consents],
        approved_actions=binding.approved_actions,
        legacy_backfill=False,
        cadence=schedule_cadence(task),
        timezone=task.time_zone,
    )
    session.add(approval)
    await session.flush([approval])
    if current is None:
        await session.flush()
        session.add_all((grant, binding))
    if slot.gap is not None:
        stage_missed_local_time_gap(session, task, grant, slot.gap, now)
