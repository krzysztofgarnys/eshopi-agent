"""Atomic, owner-scoped reminder changes in PostgreSQL."""

from collections.abc import Awaitable, Callable
from uuid import UUID, uuid4

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.shared.database import PostgresStore, database_now
from eshopi_agent.shared.rows import (
    GrantRow,
    OccurrenceRow,
    ReceiptRow,
    TaskRow,
    record_local_gap,
)
from eshopi_agent.shared.scheduling import InvalidSchedule, first_slot
from eshopi_agent.shared.tasks import (
    Change,
    Definition,
    DeliveryState,
    Outcome,
    OutcomeKind,
    Page,
    ReminderScope,
    State,
    StoreUnavailable,
    Task,
)

PAGE_SIZE = 3


def _delivery(grant: GrantRow | None) -> DeliveryState:
    if grant is None:
        return DeliveryState.UNAUTHORIZED
    return DeliveryState.HELD if grant.held_at is not None else DeliveryState.AUTHORIZED


class PostgresTaskStore(PostgresStore):
    async def has_receipt(self, key: str) -> bool:
        try:
            async with self._session() as session:
                return await session.get(ReceiptRow, key) is not None
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def list(self, owner: int, after: UUID | None) -> Page:
        statement = (
            select(TaskRow, GrantRow)
            .outerjoin(GrantRow, GrantRow.task_id == TaskRow.id)
            .where(TaskRow.owner_id == owner)
            .order_by(TaskRow.id)
        )
        if after is not None:
            statement = statement.where(TaskRow.id > after)
        try:
            async with self._session() as session:
                rows = (await session.execute(statement.limit(PAGE_SIZE + 1))).all()
                return Page(
                    tuple(
                        task.definition(_delivery(grant))
                        for task, grant in rows[:PAGE_SIZE]
                    ),
                    len(rows) > PAGE_SIZE,
                )
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def resolve(self, owner: int, selector: UUID | str) -> Task | Outcome:
        statement = select(TaskRow).where(TaskRow.owner_id == owner)
        try:
            async with self._session() as session:
                if isinstance(selector, UUID):
                    row = await session.scalar(statement.where(TaskRow.id == selector))
                    return (
                        row.definition()
                        if row is not None
                        else Outcome(OutcomeKind.MISSING)
                    )
                match = None
                rows = await session.stream_scalars(
                    statement.execution_options(yield_per=100)
                )
                async for row in rows:
                    if row.name.casefold() == selector.casefold():
                        if match is not None:
                            return Outcome(OutcomeKind.AMBIGUOUS)
                        match = row.definition()
                return match if match is not None else Outcome(OutcomeKind.MISSING)
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def create(
        self,
        owner: int,
        key: str,
        definition: Definition,
        *,
        scope: ReminderScope | None = None,
    ) -> Outcome:
        if scope is not None and not _scope_allowed(scope, owner):
            return Outcome(OutcomeKind.UNAVAILABLE)

        async def change(session: AsyncSession) -> Outcome:
            task_id = uuid4()
            schedule = definition.schedule
            row = TaskRow(
                id=task_id,
                owner_id=owner,
                task_type="reminder",
                name=definition.name,
                reminder_text=definition.reminder_text,
                frequency=schedule.frequency,
                interval_minutes=schedule.interval_minutes,
                weekday=schedule.weekday,
                local_time=schedule.local_time,
                time_zone=schedule.time_zone,
                state=State.ENABLED,
            )
            session.add(row)
            if scope is not None:
                # The grant's foreign key requires the definition to exist in this transaction.
                await session.flush()
                await _enable_delivery(session, row, scope, None)
            delivery = DeliveryState.AUTHORIZED if scope else DeliveryState.UNAUTHORIZED
            return Outcome(OutcomeKind.CREATED, task_id, State.ENABLED, delivery)

        return await self._write(key, change)

    async def change(
        self,
        owner: int,
        key: str,
        target: UUID,
        change: Change,
        *,
        scope: ReminderScope | None = None,
    ) -> Outcome:
        if scope is not None and (
            change != Change.RESUME or not _scope_allowed(scope, owner)
        ):
            return Outcome(OutcomeKind.UNAVAILABLE)

        async def apply(session: AsyncSession) -> Outcome:
            row = await session.scalar(
                select(TaskRow)
                .where(TaskRow.owner_id == owner, TaskRow.id == target)
                .with_for_update()
            )
            if row is None:
                return Outcome(OutcomeKind.MISSING)
            grant = await session.get(GrantRow, target, with_for_update=True)
            state = change.state()
            if change != Change.RESUME:
                await _cancel_pending(session, row)
                if grant is not None:
                    await session.delete(grant)
                    await session.flush()
            if state is None:
                await session.execute(
                    delete(TaskRow).where(
                        TaskRow.id == target, TaskRow.owner_id == owner
                    )
                )
                return Outcome(OutcomeKind.DELETED, target)
            if scope is not None and (
                row.state != State.ENABLED
                or grant is None
                or grant.held_at is not None
                or (grant.actor_id, grant.bot_id, grant.chat_id)
                != (scope.actor, scope.bot, scope.chat)
            ):
                await _cancel_pending(session, row)
                await _enable_delivery(session, row, scope, grant)
                row.state = state
                return Outcome(
                    OutcomeKind.UPDATED, target, state, DeliveryState.AUTHORIZED
                )
            delivery = (
                _delivery(grant)
                if change == Change.RESUME
                else DeliveryState.UNAUTHORIZED
            )
            if row.state == state:
                return Outcome(OutcomeKind.ALREADY_IN_STATE, target, state, delivery)
            row.state = state
            return Outcome(OutcomeKind.UPDATED, target, state, delivery)

        return await self._write(key, apply)

    async def _write(
        self, key: str, change: Callable[[AsyncSession], Awaitable[Outcome]]
    ) -> Outcome:
        commit_attempted = False
        try:
            async with self._session() as session:
                claimed = await session.scalar(
                    insert(ReceiptRow)
                    .values(delivery_key=key)
                    .on_conflict_do_nothing(index_elements=[ReceiptRow.delivery_key])
                    .returning(ReceiptRow.delivery_key)
                )
                if claimed is None:
                    return Outcome(OutcomeKind.ALREADY_PROCESSED)
                outcome = await change(session)
                if outcome.kind == OutcomeKind.MISSING:
                    return outcome
                await session.flush()
                commit_attempted = True
                await session.commit()
                return outcome
        except (SQLAlchemyError, InvalidSchedule):
            if commit_attempted:
                # The server may have committed even if the driver saw an error.
                return await self._verify_commit(key)
            return Outcome(OutcomeKind.UNAVAILABLE)

    async def _verify_commit(self, key: str) -> Outcome:
        try:
            if await self.has_receipt(key):
                return Outcome(OutcomeKind.ALREADY_PROCESSED)
        except StoreUnavailable:
            pass
        return Outcome(OutcomeKind.UNCERTAIN)


def _scope_allowed(scope: ReminderScope, owner: int) -> bool:
    return scope.actor == owner and all(
        type(value) is int and 0 < value <= 2**63 - 1
        for value in (scope.actor, scope.bot, scope.chat)
    )


async def _enable_delivery(
    session: AsyncSession,
    task: TaskRow,
    scope: ReminderScope,
    existing: GrantRow | None,
) -> None:
    now = await database_now(session)
    result = first_slot(task.schedule(), now)
    grant = existing if existing is not None else GrantRow(task_id=task.id)
    grant.id = uuid4()
    grant.actor_id = scope.actor
    grant.bot_id = scope.bot
    grant.chat_id = scope.chat
    grant.action = "send_reminder"
    grant.authorized_at = now
    grant.held_at = None
    grant.hold_reason = None
    if existing is None:
        session.add(grant)
    task.next_due_at = result.next_due
    if result.gap is not None:
        record_local_gap(session, task, grant, result.gap, now)


async def _cancel_pending(session: AsyncSession, task: TaskRow) -> None:
    task.next_due_at = None
    await session.execute(
        update(OccurrenceRow)
        .where(
            OccurrenceRow.task_id == task.id,
            OccurrenceRow.status.in_(("ready", "claimed", "retry_wait")),
        )
        .values(
            status="canceled",
            reason="grant_revoked",
            claim_token=None,
            claim_until=None,
            ready_at=None,
            updated_at=func.clock_timestamp(),
        )
    )
