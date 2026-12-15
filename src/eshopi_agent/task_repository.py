"""PostgreSQL mappings and atomic, owner-scoped reminder changes."""

from collections.abc import Awaitable, Callable
from datetime import datetime, time
from typing import Self
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    SmallInteger,
    String,
    Time,
    Uuid,
    delete,
    func,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Mapped, mapped_column

from eshopi_agent.tasks import (
    Change,
    Definition,
    DeliveryState,
    Frequency,
    Outcome,
    OutcomeKind,
    Page,
    ReminderScope,
    Schedule,
    State,
    StoreUnavailable,
    Task,
)
from eshopi_agent.worker.rows import Base, GrantRow, MissedRow, OccurrenceRow
from eshopi_agent.worker.scheduling import InvalidSchedule, LocalGap, first_slot

CONNECT_ARGS = {
    "connect_timeout": 5,
    "options": "-c statement_timeout=5000 -c lock_timeout=3000",
}
PAGE_SIZE = 3


def database_url(value: str) -> URL:
    try:
        url = make_url(value)
        if url.drivername != "postgresql+psycopg" or not all(
            (url.database, url.host, url.username)
        ):
            raise ValueError
        return url
    except (SQLAlchemyError, ValueError):
        raise ValueError("A valid PostgreSQL psycopg URL is required") from None


class TaskRow(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint("owner_id > 0", name="ck_tasks_owner"),
        CheckConstraint("task_type = 'reminder'", name="ck_tasks_type"),
        CheckConstraint("length(btrim(name)) > 0", name="ck_tasks_name"),
        CheckConstraint("length(btrim(reminder_text)) > 0", name="ck_tasks_text"),
        CheckConstraint("state IN ('enabled', 'paused')", name="ck_tasks_state"),
        CheckConstraint(
            "(frequency = 'interval' AND interval_minutes IS NOT NULL AND "
            "interval_minutes > 0 AND weekday IS NULL AND local_time IS NULL "
            "AND time_zone IS NULL) OR "
            "(frequency IN ('daily', 'weekly') AND interval_minutes IS NULL AND "
            "local_time IS NOT NULL AND local_time < TIME '24:00' AND "
            "EXTRACT(SECOND FROM local_time) = 0 AND time_zone IS NOT NULL AND "
            "length(time_zone) > 0 AND ((frequency = 'daily' AND weekday IS NULL) OR "
            "(frequency = 'weekly' AND weekday IS NOT NULL AND weekday BETWEEN 1 AND 7)))",
            name="ck_tasks_schedule",
        ),
        Index("ix_tasks_owner_id_id", "owner_id", "id"),
        Index(
            "ix_tasks_next_due_at_id",
            "next_due_at",
            "id",
            postgresql_where=text("next_due_at IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    owner_id: Mapped[int] = mapped_column(BigInteger)
    task_type: Mapped[str] = mapped_column(String(8))
    name: Mapped[str] = mapped_column(String(80))
    reminder_text: Mapped[str] = mapped_column(String(400))
    frequency: Mapped[str] = mapped_column(String(8))
    interval_minutes: Mapped[int | None] = mapped_column(Integer)
    weekday: Mapped[int | None] = mapped_column(SmallInteger)
    local_time: Mapped[time | None] = mapped_column(Time)
    time_zone: Mapped[str | None] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(7))
    next_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def schedule(self) -> Schedule:
        return Schedule(
            Frequency(self.frequency),
            self.interval_minutes,
            self.weekday,
            self.local_time,
            self.time_zone,
        )

    def definition(self, delivery: DeliveryState = DeliveryState.UNAUTHORIZED) -> Task:
        return Task(
            self.id,
            Definition(self.name, self.reminder_text, self.schedule()),
            State(self.state),
            delivery,
        )


class ReceiptRow(Base):
    __tablename__ = "mutation_receipts"

    delivery_key: Mapped[str] = mapped_column(String(71), primary_key=True)


async def database_now(session: AsyncSession) -> datetime:
    return (
        await session.execute(
            select(func.clock_timestamp(type_=DateTime(timezone=True)))
        )
    ).scalar_one()


def record_local_gap(
    session: AsyncSession, task: TaskRow, grant: GrantRow, gap: LocalGap, now: datetime
) -> None:
    session.add(
        MissedRow(
            id=uuid4(),
            task_id=task.id,
            task_type=task.task_type,
            grant_id=grant.id,
            kind="local_time_gap",
            first_local_slot=gap.first,
            last_local_slot=gap.last,
            time_zone=gap.zone,
            recorded_at=now,
        )
    )


def _delivery(grant: GrantRow | None) -> DeliveryState:
    if grant is None:
        return DeliveryState.UNAUTHORIZED
    return DeliveryState.HELD if grant.held_at is not None else DeliveryState.AUTHORIZED


class PostgresTaskStore:
    def __init__(self, url: URL) -> None:
        self._engine = create_async_engine(
            url, hide_parameters=True, connect_args=CONNECT_ARGS, pool_timeout=5
        )
        self._session = async_sessionmaker(self._engine, expire_on_commit=False)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._engine.dispose()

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
