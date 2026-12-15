"""Independent, send-only scheduled worker process."""

import asyncio
import logging
import os
import signal
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol, Self
from urllib.parse import quote

from sqlalchemy.engine import URL
from telegram import Bot

from eshopi_agent.communication import telegram_identity
from eshopi_agent.scheduled_execution import (
    ExecutionStore,
    Handler,
    WorkerIdentity,
    execute_one,
    reminder_handler,
)
from eshopi_agent.scheduled_repository import PostgresScheduledStore
from eshopi_agent.task_repository import database_url
from eshopi_agent.tasks import StoreUnavailable
from eshopi_agent.telegram_delivery import TelegramDelivery

LOG = logging.getLogger(__name__)
IDLE_SECONDS = 2


@dataclass(frozen=True)
class WorkerSettings:
    token: str = field(repr=False)
    actor: int
    url: URL = field(repr=False)
    protected: tuple[str, ...] = field(repr=False)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Self:
        token, actor = telegram_identity(env)
        raw_url = env.get("ESHOPI_DATABASE_URL", "")
        url = database_url(raw_url)
        password = url.password or ""
        return cls(
            token, actor, url, (token, raw_url, password, quote(password, safe=""))
        )


class WorkerStore(ExecutionStore, Protocol):
    async def recover(self, identity: WorkerIdentity) -> int: ...
    async def materialize(self, identity: WorkerIdentity) -> int: ...


async def run_worker(
    store: WorkerStore,
    identity: WorkerIdentity,
    handlers: Mapping[str, Handler],
    stop: asyncio.Event,
) -> None:
    while not stop.is_set():
        try:
            recovered = await store.recover(identity)
            if stop.is_set():
                break
            materialized = await store.materialize(identity)
            executed = await execute_one(store, identity, handlers, stop)
            if recovered or materialized or executed:
                continue
        except StoreUnavailable:
            LOG.warning(
                "actor=%s operation=database result=unavailable", identity.actor
            )
        try:
            await asyncio.wait_for(stop.wait(), timeout=IDLE_SECONDS)
        except TimeoutError:
            pass


async def run(settings: WorkerSettings) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    previous = {
        signum: signal.signal(signum, lambda *_: loop.call_soon_threadsafe(stop.set))
        for signum in (signal.SIGINT, signal.SIGTERM)
    }
    try:
        # Bot initialization resolves the bot identity and never starts Telegram polling.
        async with (
            Bot(settings.token) as bot,
            PostgresScheduledStore(settings.url) as store,
        ):
            identity = WorkerIdentity(settings.actor, bot.id)
            handler = reminder_handler(TelegramDelivery(bot).send, settings.protected)
            LOG.info("actor=%s operation=worker_start result=ready", identity.actor)
            await run_worker(store, identity, {"reminder": handler}, stop)
    finally:
        for signum, callback in previous.items():
            signal.signal(signum, callback)
        LOG.info("actor=%s operation=worker_stop result=stopped", settings.actor)


def main() -> int:
    handler = logging.StreamHandler()
    handler.addFilter(
        lambda record: (
            record.name
            in {
                LOG.name,
                "eshopi_agent.scheduled_repository",
                "eshopi_agent.scheduled_execution",
            }
        )
    )
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[handler],
        force=True,
    )
    try:
        settings = WorkerSettings.from_env(os.environ)
    except ValueError:
        LOG.error("operation=worker_start result=invalid_configuration")
        return 2
    try:
        loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        asyncio.run(run(settings), loop_factory=loop_factory)
    except KeyboardInterrupt:
        return 0
    except Exception:
        LOG.error("operation=worker result=terminal_failure")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
