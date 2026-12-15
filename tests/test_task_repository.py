import asyncio
import os
import sys
from collections.abc import Coroutine
from datetime import time
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from alembic import command
from eshopi_agent.bot.task_repository import PostgresTaskStore
from eshopi_agent.shared.database import database_url
from eshopi_agent.shared.tasks import (
    Change,
    Definition,
    Frequency,
    OutcomeKind,
    Schedule,
    State,
    Task,
)

pytestmark = pytest.mark.postgres


@pytest.fixture(scope="module")
def url() -> URL:
    value = os.environ.get("ESHOPI_TEST_DATABASE_URL", "")
    if not value:
        pytest.fail("Set ESHOPI_TEST_DATABASE_URL for the PostgreSQL suite.")
    url = database_url(value)
    if not (url.database or "").endswith("_test"):
        pytest.fail(
            "The PostgreSQL suite requires a separate database whose name ends in _test."
        )
    config = Config("alembic.ini")
    config.attributes["database_url"] = value
    command.upgrade(config, "head")
    command.check(config)
    return url


def run(test: Coroutine[object, object, None]) -> None:
    asyncio.run(
        test,
        loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
    )


def test_atomic_receipt_concurrent_replay_restart_and_delete(url: URL) -> None:
    async def scenario() -> None:
        owner = uuid4().int % (2**62) + 1
        key = f"test:{uuid4()}"
        interval = Definition(
            "Stock", "Check shelves", Schedule(Frequency.INTERVAL, 120)
        )
        async with PostgresTaskStore(url) as first, PostgresTaskStore(url) as second:
            results = await asyncio.gather(
                first.create(owner, key, interval),
                second.create(owner, key, interval),
            )
            assert {result.kind for result in results} == {
                OutcomeKind.CREATED,
                OutcomeKind.ALREADY_PROCESSED,
            }
            task_id = next(
                result.task_id
                for result in results
                if result.kind == OutcomeKind.CREATED
            )
            assert task_id is not None
        async with PostgresTaskStore(url) as store:
            assert len((await store.list(owner, None)).tasks) == 1
            assert not (await store.list(owner + 1, None)).tasks
            assert (
                await store.create(owner, key, interval)
            ).kind == OutcomeKind.ALREADY_PROCESSED
            assert (
                await store.change(owner + 1, f"test:{uuid4()}", task_id, Change.DELETE)
            ).kind == OutcomeKind.MISSING
            paused = await asyncio.gather(
                store.change(owner, f"test:{uuid4()}", task_id, Change.PAUSE),
                store.change(owner, f"test:{uuid4()}", task_id, Change.PAUSE),
            )
            assert {result.kind for result in paused} == {
                OutcomeKind.UPDATED,
                OutcomeKind.ALREADY_IN_STATE,
            }
            assert all(result.state == State.PAUSED for result in paused)
        async with PostgresTaskStore(url) as store:
            task = await store.resolve(owner, task_id)
            assert isinstance(task, Task)
            assert task.state == State.PAUSED
            assert (
                await store.change(owner, f"test:{uuid4()}", task_id, Change.PAUSE)
            ).kind == OutcomeKind.ALREADY_IN_STATE
            assert (
                await store.change(owner, f"test:{uuid4()}", task_id, Change.RESUME)
            ).state == State.ENABLED
            assert (
                await store.change(owner, f"test:{uuid4()}", task_id, Change.DELETE)
            ).kind == OutcomeKind.DELETED
            assert (
                await store.change(owner, f"test:{uuid4()}", task_id, Change.PAUSE)
            ).kind == OutcomeKind.MISSING
            assert await store.has_receipt(key)
            assert (
                await store.create(owner, key, interval)
            ).kind == OutcomeKind.ALREADY_PROCESSED
            assert not (await store.list(owner, None)).tasks

    run(scenario())


def test_schedule_constraints_rollback_and_pagination(url: URL) -> None:
    async def scenario() -> None:
        owner = uuid4().int % (2**62) + 1
        key = f"test:{uuid4()}"
        invalid = Definition("Stock", "Count", Schedule(Frequency.INTERVAL, 0))
        daily = Definition(
            "Stock",
            "Count",
            Schedule(Frequency.DAILY, local_time=time(10), time_zone="UTC"),
        )
        weekly = Definition(
            "Weekly",
            "Count",
            Schedule(Frequency.WEEKLY, weekday=1, local_time=time(12), time_zone="UTC"),
        )
        async with PostgresTaskStore(url) as store:
            assert (
                await store.create(owner, key, invalid)
            ).kind == OutcomeKind.UNAVAILABLE
            assert not await store.has_receipt(key)
            for identity, task in [
                (key, daily),
                (f"test:{uuid4()}", daily),
                (f"test:{uuid4()}", weekly),
                (f"test:{uuid4()}", weekly),
            ]:
                assert (
                    await store.create(owner, identity, task)
                ).kind == OutcomeKind.CREATED
            ambiguous = await store.resolve(owner, "STOCK")
            assert not isinstance(ambiguous, Task)
            assert ambiguous.kind == OutcomeKind.AMBIGUOUS
            first = await store.list(owner, None)
            assert len(first.tasks) == 3 and first.more
            second = await store.list(owner, first.tasks[-1].id)
            assert len(second.tasks) == 1 and not second.more
            assert {
                task.definition.schedule.frequency
                for task in (*first.tasks, *second.tasks)
            } == {Frequency.DAILY, Frequency.WEEKLY}

    run(scenario())


@pytest.mark.parametrize("recorded", [True, False])
def test_interrupted_commit_uses_receipt_without_claiming_unverified_success(
    url: URL, monkeypatch: pytest.MonkeyPatch, recorded: bool
) -> None:
    commit = AsyncSession.commit

    async def interrupted(session: AsyncSession) -> None:
        if recorded:
            await commit(session)
        raise OperationalError("commit", None, OSError("test interruption"))

    monkeypatch.setattr(AsyncSession, "commit", interrupted)

    async def scenario() -> None:
        owner = uuid4().int % (2**62) + 1
        key = f"test:{uuid4()}"
        task = Definition("Stock", "Count", Schedule(Frequency.INTERVAL, 5))
        async with PostgresTaskStore(url) as store:
            outcome = await store.create(owner, key, task)
            assert outcome.kind == (
                OutcomeKind.ALREADY_PROCESSED if recorded else OutcomeKind.UNCERTAIN
            )
            assert await store.has_receipt(key) is recorded
            assert len((await store.list(owner, None)).tasks) == int(recorded)

    run(scenario())
