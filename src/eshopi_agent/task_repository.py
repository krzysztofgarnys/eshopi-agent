"""PostgreSQL mappings and atomic, owner-scoped reminder changes."""

from collections.abc import Awaitable, Callable
from datetime import time
from typing import Self
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    Time,
    Uuid,
    delete,
    select,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from eshopi_agent.tasks import (
    Change,
    Definition,
    Frequency,
    Outcome,
    OutcomeKind,
    Page,
    Schedule,
    State,
    StoreUnavailable,
    Task,
)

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


class Base(DeclarativeBase):
    pass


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

    def definition(self) -> Task:
        schedule = Schedule(
            Frequency(self.frequency),
            self.interval_minutes,
            self.weekday,
            self.local_time,
            self.time_zone,
        )
        return Task(
            self.id,
            Definition(self.name, self.reminder_text, schedule),
            State(self.state),
        )


class ReceiptRow(Base):
    __tablename__ = "mutation_receipts"

    delivery_key: Mapped[str] = mapped_column(String(71), primary_key=True)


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
            select(TaskRow).where(TaskRow.owner_id == owner).order_by(TaskRow.id)
        )
        if after is not None:
            statement = statement.where(TaskRow.id > after)
        try:
            async with self._session() as session:
                rows = (await session.scalars(statement.limit(PAGE_SIZE + 1))).all()
                return Page(
                    tuple(row.definition() for row in rows[:PAGE_SIZE]),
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

    async def create(self, owner: int, key: str, definition: Definition) -> Outcome:
        async def change(session: AsyncSession) -> Outcome:
            task_id = uuid4()
            schedule = definition.schedule
            session.add(
                TaskRow(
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
            )
            return Outcome(OutcomeKind.CREATED, task_id, State.ENABLED)

        return await self._write(key, change)

    async def change(
        self, owner: int, key: str, target: UUID, change: Change
    ) -> Outcome:
        async def apply(session: AsyncSession) -> Outcome:
            row = await session.scalar(
                select(TaskRow)
                .where(TaskRow.owner_id == owner, TaskRow.id == target)
                .with_for_update()
            )
            if row is None:
                return Outcome(OutcomeKind.MISSING)
            state = change.state()
            if state is None:
                await session.execute(
                    delete(TaskRow).where(
                        TaskRow.id == target, TaskRow.owner_id == owner
                    )
                )
                return Outcome(OutcomeKind.DELETED, target)
            if row.state == state:
                return Outcome(OutcomeKind.ALREADY_IN_STATE, target, state)
            row.state = state
            return Outcome(OutcomeKind.UPDATED, target, state)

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
        except SQLAlchemyError:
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
