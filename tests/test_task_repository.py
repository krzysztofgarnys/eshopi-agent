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
from eshopi_agent.persistence.database import database_url
from eshopi_agent.persistence.tasks import task_commands
from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.shared.tasks import (
    Change,
    Definition,
    DeliveryState,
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
            assert len(await store.list(owner)) == 1
            assert not await store.list(owner + 1)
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
            assert not await store.list(owner)

    run(scenario())


def test_schedule_constraints_and_complete_owner_listing(
    url: URL, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(task_commands, "LIST_BATCH_SIZE", 2)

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
            task_ids = []
            for identity, task in [
                (key, daily),
                (f"test:{uuid4()}", daily),
                (f"test:{uuid4()}", weekly),
                (f"test:{uuid4()}", weekly),
            ]:
                created = await store.create(owner, identity, task)
                assert created.kind == OutcomeKind.CREATED
                assert created.task_id is not None
                task_ids.append(created.task_id)
            assert (
                await store.create(owner + 1, f"test:{uuid4()}", daily)
            ).kind == OutcomeKind.CREATED
            paused_id = task_ids[0]
            assert (
                await store.change(owner, f"test:{uuid4()}", paused_id, Change.PAUSE)
            ).kind == OutcomeKind.UPDATED
            ambiguous = await store.resolve(owner, "STOCK")
            assert isinstance(ambiguous, tuple)
            assert [task.id for task in ambiguous] == sorted(task_ids[:2])
            tasks = await store.list(owner)
            assert [task.id for task in tasks] == sorted(task_ids)
            assert sum(task.definition.name == "Stock" for task in tasks) == 2
            paused = next(task for task in tasks if task.id == paused_id)
            assert paused.state == State.PAUSED
            assert paused.delivery == DeliveryState.UNAUTHORIZED
            assert {task.definition.schedule.frequency for task in tasks} == {
                Frequency.DAILY,
                Frequency.WEEKLY,
            }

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
            assert len(await store.list(owner)) == int(recorded)

    run(scenario())
