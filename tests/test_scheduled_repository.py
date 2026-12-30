import asyncio
import os
import sys
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, func, select, text, update
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from alembic import command
from eshopi_agent.persistence.database import CONNECT_ARGS, database_url
from eshopi_agent.persistence.tasks.attempt_models import AttemptRow
from eshopi_agent.persistence.tasks.models import (
    GrantRow,
    MissedRow,
    OccurrenceRow,
    TaskRow,
)
from eshopi_agent.persistence.tasks.scheduling import PostgresScheduledStore
from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.persistence.workflows.execution import PostgresWorkflowExecution
from eshopi_agent.shared.tasks import (
    Change,
    Definition,
    Frequency,
    OutcomeKind,
    ReminderScope,
    Schedule,
)
from eshopi_agent.worker.execution import (
    DeliveryResult,
    Reason,
    ResultKind,
    WorkerIdentity,
    execute_one,
    reminder_handler,
)

pytestmark = pytest.mark.postgres
BODY = "private reminder sentinel"
BOT = 456
CHAT = 789


@pytest.fixture(scope="module")
def url() -> URL:
    value = os.environ.get("ESHOPI_TEST_DATABASE_URL", "")
    if not value:
        pytest.fail("Set ESHOPI_TEST_DATABASE_URL for the PostgreSQL suite.")
    parsed = database_url(value)
    if not (parsed.database or "").endswith("_test"):
        pytest.fail("Use a separate disposable database with a name ending in _test.")
    config = Config("alembic.ini")
    config.attributes["database_url"] = value
    command.upgrade(config, "head")
    command.check(config)
    return parsed


def run(scenario: Coroutine[object, object, None]) -> None:
    asyncio.run(
        scenario,
        loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
    )


def identity() -> WorkerIdentity:
    return WorkerIdentity(uuid4().int % (2**62) + 1, BOT)


def consent(who: WorkerIdentity) -> ReminderScope:
    return ReminderScope(who.actor, who.bot, CHAT)


def key() -> str:
    return f"test:{uuid4()}"


async def reminder(
    store: PostgresTaskStore,
    session: AsyncSession,
    who: WorkerIdentity,
    *,
    interval: int = 1,
    late: timedelta = timedelta(seconds=2),
) -> UUID:
    definition = Definition("Stock", BODY, Schedule(Frequency.INTERVAL, interval))
    saved = await store.create(who.actor, key(), definition, scope=consent(who))
    assert saved.kind == OutcomeKind.CREATED and saved.task_id is not None
    await session.execute(
        update(TaskRow)
        .where(TaskRow.id == saved.task_id)
        .values(
            next_due_at=datetime.now(UTC) - late,
        )
    )
    await session.commit()
    return saved.task_id


def test_upgrade_from_004_does_not_authorize_legacy_tasks(url: URL) -> None:
    schema = f"scheduler_test_{uuid4().hex}"
    engine = create_engine(url, hide_parameters=True, connect_args=CONNECT_ARGS)
    try:
        with engine.connect() as connection:
            connection.execute(CreateSchema(schema))
            connection.commit()
            try:
                connection.execute(text(f"SET search_path TO {schema}"))
                connection.commit()
                config = Config("alembic.ini")
                config.attributes["connection"] = connection
                command.upgrade(config, "0001_task_management")
                connection.execute(
                    text(
                        "INSERT INTO tasks (id, owner_id, task_type, name, reminder_text, frequency, "
                        "interval_minutes, state) VALUES "
                        "(:id, 1, 'reminder', 'legacy', 'example', 'interval', 2, 'enabled')"
                    ),
                    {"id": uuid4()},
                )
                connection.execute(
                    text("INSERT INTO mutation_receipts VALUES ('legacy-test')")
                )
                connection.commit()
                command.upgrade(config, "head")
                assert connection.execute(
                    text("SELECT state, next_due_at FROM tasks")
                ).one() == ("enabled", None)
                assert (
                    connection.execute(
                        text("SELECT count(*) FROM reminder_delivery_grants")
                    ).scalar_one()
                    == 0
                )
                assert (
                    connection.execute(
                        text("SELECT delivery_key FROM mutation_receipts")
                    ).scalar_one()
                    == "legacy-test"
                )
                connection.rollback()
            finally:
                connection.rollback()
                connection.execute(DropSchema(schema, cascade=True))
                connection.commit()
    finally:
        engine.dispose()


def test_two_workers_claim_once_and_history_survives_delete(url: URL) -> None:
    async def scenario() -> None:
        engine = create_async_engine(url, connect_args=CONNECT_ARGS)
        who = identity()
        try:
            async with (
                AsyncSession(engine) as session,
                PostgresScheduledStore(url) as first,
                PostgresScheduledStore(url) as second,
                PostgresTaskStore(url) as tasks,
            ):
                task = await reminder(tasks, session, who)
                barrier = asyncio.Barrier(2)

                async def materialize(store: PostgresScheduledStore) -> int:
                    await barrier.wait()
                    return await store.materialize(who)

                assert (
                    sum(await asyncio.gather(materialize(first), materialize(second)))
                    == 1
                )

                async def claim(store: PostgresScheduledStore) -> bool:
                    await barrier.wait()
                    lease = await store.claim(who)
                    if lease is None:
                        return False
                    grant = await store.permit(lease, who, True)
                    assert grant is not None
                    assert await second.permit(lease, who, True) is None
                    assert await store.finish(
                        grant, DeliveryResult(ResultKind.DELIVERED, reference="88")
                    )
                    return True

                assert sum(await asyncio.gather(claim(first), claim(second))) == 1
                assert (
                    await tasks.change(who.actor, key(), task, Change.DELETE)
                ).kind == OutcomeKind.DELETED
            async with (
                PostgresScheduledStore(url) as restarted,
                AsyncSession(engine) as session,
            ):
                assert await restarted.claim(who) is None
                row = (
                    await session.scalars(
                        select(OccurrenceRow).where(OccurrenceRow.task_id == task)
                    )
                ).one()
                attempt = await session.get(AttemptRow, (row.id, 1))
                assert (row.task_type, row.status) == ("reminder", "delivered")
                assert attempt is not None and attempt.provider_reference == "88"
                assert BODY not in repr(row.__dict__) + repr(attempt.__dict__)
        finally:
            await engine.dispose()

    run(scenario())


def test_stop_before_dispatch_and_regrant_preserve_authority(url: URL) -> None:
    async def scenario() -> None:
        engine = create_async_engine(url, connect_args=CONNECT_ARGS)
        who = identity()
        try:
            async with (
                AsyncSession(engine) as session,
                PostgresScheduledStore(url) as worker,
                PostgresTaskStore(url) as tasks,
            ):
                task = await reminder(tasks, session, who)
                grant = await session.get(GrantRow, task)
                assert grant is not None
                original = grant.id
                await session.commit()
                assert await worker.materialize(who) == 1
                claim = await worker.claim(who)
                assert claim is not None
                assert (
                    await tasks.change(who.actor, key(), task, Change.PAUSE)
                ).kind == OutcomeKind.UPDATED
                restore = key()
                assert (
                    await tasks.change(
                        who.actor, restore, task, Change.RESUME, scope=consent(who)
                    )
                ).kind == OutcomeKind.UPDATED
                assert (
                    await tasks.change(
                        who.actor, restore, task, Change.RESUME, scope=consent(who)
                    )
                ).kind == OutcomeKind.ALREADY_PROCESSED
                assert await worker.permit(claim, who, True) is None
                # A new non-replay resume for identical active scope preserves cadence and grant.
                await session.refresh(grant)
                assert grant.id != original and grant.chat_id == CHAT
                task_row = await session.get(TaskRow, task)
                assert task_row is not None
                due = task_row.next_due_at
                assert (
                    await tasks.change(
                        who.actor, key(), task, Change.RESUME, scope=consent(who)
                    )
                ).kind == OutcomeKind.ALREADY_IN_STATE
                await session.refresh(task_row)
                assert task_row.next_due_at == due
                await session.execute(
                    update(TaskRow)
                    .where(TaskRow.id == task)
                    .values(next_due_at=func.clock_timestamp())
                )
                await session.commit()
                assert await worker.materialize(who) == 1
                wrong_bot_claim = await worker.claim(who)
                assert wrong_bot_claim is not None
                assert (
                    await worker.permit(
                        wrong_bot_claim, WorkerIdentity(who.actor, BOT + 1), True
                    )
                    is None
                )
                denied = await session.get(OccurrenceRow, wrong_bot_claim.occurrence_id)
                assert denied is not None and denied.reason == "scope_denied"
        finally:
            await engine.dispose()

    run(scenario())


def test_restart_reclaims_only_before_send_and_holds_uncertainty(url: URL) -> None:
    async def scenario() -> None:
        engine = create_async_engine(url, connect_args=CONNECT_ARGS)
        who = identity()
        try:
            async with (
                AsyncSession(engine) as session,
                PostgresScheduledStore(url) as worker,
                PostgresTaskStore(url) as tasks,
            ):
                task = await reminder(tasks, session, who)
                assert await worker.materialize(who) == 1
                old = await worker.claim(who)
                assert old is not None
                await session.execute(
                    update(OccurrenceRow)
                    .where(OccurrenceRow.id == old.occurrence_id)
                    .values(
                        claim_until=datetime.now(UTC) - timedelta(seconds=1),
                    )
                )
                await session.commit()
            async with (
                AsyncSession(engine) as session,
                PostgresScheduledStore(url) as restarted,
            ):
                fresh = await restarted.claim(who)
                assert (
                    fresh is not None
                    and fresh.occurrence_id == old.occurrence_id
                    and fresh.token != old.token
                )
                assert await restarted.permit(old, who, True) is None
                dispatch = await restarted.permit(fresh, who, True)
                assert dispatch is not None and dispatch.attempt == 1
                await session.execute(
                    update(OccurrenceRow)
                    .where(OccurrenceRow.id == old.occurrence_id)
                    .values(
                        claim_until=datetime.now(UTC) - timedelta(seconds=1),
                    )
                )
                await session.commit()
            async with (
                AsyncSession(engine) as session,
                PostgresScheduledStore(url) as restarted,
                PostgresTaskStore(url) as tasks,
                PostgresWorkflowExecution(url) as workflows,
            ):
                assert await restarted.claim(who) is None
                assert await workflows.recover_expired(who) is None
                assert await restarted.recover(who) == 1
                assert await restarted.recover(who) == 0
                assert not await restarted.finish(
                    dispatch, DeliveryResult(ResultKind.DELIVERED, reference="17")
                )
                grant = await session.get(GrantRow, task)
                row = await session.get(OccurrenceRow, old.occurrence_id)
                assert grant is not None and grant.hold_reason == "dispatch_expired"
                assert row is not None and row.status == "review_required"
                assert (
                    await tasks.change(
                        who.actor, key(), task, Change.RESUME, scope=consent(who)
                    )
                ).kind == OutcomeKind.UPDATED
                assert await restarted.claim(who) is None
                await session.refresh(row)
                assert row.status == "review_required"
        finally:
            await engine.dispose()

    run(scenario())


@pytest.mark.parametrize("recorded", [True, False])
def test_ambiguous_intent_commit_verifies_exact_durable_marker(
    url: URL, monkeypatch: pytest.MonkeyPatch, recorded: bool
) -> None:
    async def scenario() -> None:
        engine = create_async_engine(url, connect_args=CONNECT_ARGS)
        who = identity()
        try:
            async with (
                AsyncSession(engine) as session,
                PostgresScheduledStore(url) as worker,
                PostgresTaskStore(url) as tasks,
            ):
                await reminder(tasks, session, who)
                assert await worker.materialize(who) == 1
                claim = await worker.claim(who)
                assert claim is not None
                commit = AsyncSession.commit

                async def interrupted(target: AsyncSession) -> None:
                    if recorded:
                        await commit(target)
                    raise OperationalError(
                        "commit", None, OSError("injected interruption")
                    )

                with monkeypatch.context() as patch:
                    patch.setattr(AsyncSession, "commit", interrupted)
                    grant = await worker.permit(claim, who, True)
                assert (grant is not None) is recorded
                attempt = await session.get(AttemptRow, (claim.occurrence_id, 1))
                assert (attempt is not None) is recorded
                if grant is not None:
                    assert await worker.permit(claim, who, True) is None
        finally:
            await engine.dispose()

    run(scenario())


def test_retry_cap_and_other_tasks_progress_while_a_retry_is_open(url: URL) -> None:
    async def scenario() -> None:
        engine = create_async_engine(url, connect_args=CONNECT_ARGS)
        who = identity()
        try:
            async with (
                AsyncSession(engine) as session,
                PostgresScheduledStore(url) as worker,
                PostgresTaskStore(url) as tasks,
            ):
                task = await reminder(tasks, session, who)
                assert await worker.materialize(who) == 1
                claim = await worker.claim(who)
                assert claim is not None
                occurrence = claim.occurrence_id
                assert claim.task_id == task
                for attempt_no in range(1, 4):
                    dispatch = await worker.permit(claim, who, True)
                    assert dispatch is not None and dispatch.attempt == attempt_no
                    assert await worker.finish(
                        dispatch,
                        DeliveryResult(ResultKind.TEMPORARY, Reason.RATE_LIMITED),
                    )
                    if attempt_no == 3:
                        break
                    assert await worker.claim(who) is None
                    if attempt_no == 1:
                        other = await reminder(tasks, session, who)
                        await session.execute(
                            update(TaskRow)
                            .where(TaskRow.id == task)
                            .values(
                                next_due_at=func.clock_timestamp(),
                            )
                        )
                        await session.commit()
                        assert await worker.materialize(who) == 1
                        other_claim = await worker.claim(who)
                        assert other_claim is not None and other_claim.task_id == other
                        other_dispatch = await worker.permit(other_claim, who, True)
                        assert other_dispatch is not None
                        assert await worker.finish(
                            other_dispatch,
                            DeliveryResult(ResultKind.DELIVERED, reference="77"),
                        )
                    await session.execute(
                        update(OccurrenceRow)
                        .where(OccurrenceRow.id == occurrence)
                        .values(
                            ready_at=func.clock_timestamp(),
                        )
                    )
                    await session.commit()
                    claim = await worker.claim(who)
                    assert claim is not None and claim.occurrence_id == occurrence
                row = await session.get(OccurrenceRow, occurrence)
                assert (
                    row is not None
                    and row.status == "failed"
                    and row.reason == "retry_exhausted"
                )
                assert await worker.claim(who) is None
        finally:
            await engine.dispose()

    run(scenario())


def test_downtime_materialization_is_paged_and_compacts_missed_slots(url: URL) -> None:
    async def scenario() -> None:
        engine = create_async_engine(url, connect_args=CONNECT_ARGS)
        who = identity()
        try:
            async with (
                AsyncSession(engine) as session,
                PostgresScheduledStore(url) as worker,
                PostgresTaskStore(url) as tasks,
            ):
                for _ in range(17):
                    await reminder(tasks, session, who, late=timedelta(days=400))
                assert await worker.materialize(who) == 16
                assert await worker.materialize(who) == 1
                assert await worker.materialize(who) == 0
                reminders = select(TaskRow.id).where(TaskRow.owner_id == who.actor)
                summary_count = await session.scalar(
                    select(func.count())
                    .select_from(MissedRow)
                    .where(
                        MissedRow.task_id.in_(reminders),
                    )
                )
                occurrences = await session.scalar(
                    select(func.count())
                    .select_from(OccurrenceRow)
                    .where(
                        OccurrenceRow.actor_id == who.actor,
                    )
                )
                assert summary_count == 17 and occurrences == 17
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(TaskRow)
                        .where(
                            TaskRow.owner_id == who.actor,
                            TaskRow.next_due_at > func.clock_timestamp(),
                        )
                    )
                    == 17
                )
        finally:
            await engine.dispose()

    run(scenario())


def test_worker_delivers_interval_daily_and_weekly_and_keeps_cursors(url: URL) -> None:
    async def scenario() -> None:
        engine = create_async_engine(url, connect_args=CONNECT_ARGS)
        who = identity()
        due = (datetime.now(UTC) - timedelta(minutes=2)).replace(
            second=0, microsecond=0
        )
        clock = due.time().replace(tzinfo=None)
        schedules = (
            (Schedule(Frequency.INTERVAL, 5), timedelta(minutes=5)),
            (
                Schedule(Frequency.DAILY, local_time=clock, time_zone="UTC"),
                timedelta(days=1),
            ),
            (
                Schedule(
                    Frequency.WEEKLY,
                    weekday=due.isoweekday(),
                    local_time=clock,
                    time_zone="UTC",
                ),
                timedelta(days=7),
            ),
        )
        sent: list[tuple[int, str]] = []
        expected = {}

        async def send(chat: int, reminder: str) -> DeliveryResult:
            sent.append((chat, reminder))
            return DeliveryResult(ResultKind.DELIVERED, reference=str(len(sent)))

        try:
            async with (
                AsyncSession(engine) as session,
                PostgresScheduledStore(url) as worker,
                PostgresTaskStore(url) as tasks,
            ):
                for schedule, advance in schedules:
                    saved = await tasks.create(
                        who.actor,
                        key(),
                        Definition(schedule.frequency, BODY, schedule),
                        scope=consent(who),
                    )
                    assert saved.task_id is not None
                    expected[saved.task_id] = due + advance
                await session.execute(
                    update(TaskRow)
                    .where(TaskRow.id.in_(expected))
                    .values(next_due_at=due)
                )
                await session.commit()
                assert await worker.materialize(who) == 3
                handlers = {"reminder": reminder_handler(send, ())}
                for _ in schedules:
                    assert await execute_one(worker, who, handlers, asyncio.Event())
                assert sent == [(CHAT, BODY)] * 3
            async with (
                AsyncSession(engine) as session,
                PostgresScheduledStore(url) as restarted,
            ):
                assert await restarted.claim(who) is None
                for task_id, next_due in expected.items():
                    task = await session.get(TaskRow, task_id)
                    assert task is not None and task.next_due_at == next_due
                    row = (
                        await session.scalars(
                            select(OccurrenceRow).where(
                                OccurrenceRow.task_id == task_id
                            )
                        )
                    ).one()
                    assert row.status == "delivered" and row.due_at == due
        finally:
            await engine.dispose()

    run(scenario())


@pytest.mark.parametrize("permit_first", [False, True])
def test_delete_at_the_dispatch_boundary_preserves_only_authorized_outcomes(
    url: URL, permit_first: bool
) -> None:
    async def scenario() -> None:
        engine = create_async_engine(url, connect_args=CONNECT_ARGS)
        who = identity()
        try:
            async with (
                AsyncSession(engine) as session,
                PostgresScheduledStore(url) as worker,
                PostgresTaskStore(url) as tasks,
            ):
                task = await reminder(tasks, session, who)
                assert await worker.materialize(who) == 1
                claim = await worker.claim(who)
                assert claim is not None
                permit = await worker.permit(claim, who, True) if permit_first else None
                assert (
                    await tasks.change(who.actor, key(), task, Change.DELETE)
                ).kind == OutcomeKind.DELETED
                assert await worker.permit(claim, who, True) is None
                if permit_first:
                    assert permit is not None
                    assert await worker.finish(
                        permit, DeliveryResult(ResultKind.DELIVERED, reference="5")
                    )
                row = await session.get(OccurrenceRow, claim.occurrence_id)
                attempt = await session.get(AttemptRow, (claim.occurrence_id, 1))
                assert row is not None
                assert row.status == ("delivered" if permit_first else "canceled")
                assert (attempt is not None) is permit_first
        finally:
            await engine.dispose()

    run(scenario())
