"""Independent scheduled worker process with a send-only Telegram connection."""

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

from eshopi_agent.shared.database import database_url
from eshopi_agent.shared.tasks import EMAIL_MONITOR, REMINDER, StoreUnavailable
from eshopi_agent.shared.telegram_identity import telegram_identity
from eshopi_agent.worker.credential_crypto import (
    KEY_ENV,
    CredentialCipher,
    CredentialError,
)
from eshopi_agent.worker.email_monitor import email_handler, email_preparation
from eshopi_agent.worker.execution import (
    ExecutionStore,
    Handler,
    Preparation,
    WorkerIdentity,
    execute_one,
    reminder_handler,
)
from eshopi_agent.worker.repository import PostgresScheduledStore
from eshopi_agent.worker.telegram_delivery import TelegramDelivery

LOG = logging.getLogger(__name__)
IDLE_SECONDS = 2


@dataclass(frozen=True)
class WorkerSettings:
    token: str = field(repr=False)
    actor: int
    url: URL = field(repr=False)
    protected: tuple[str, ...] = field(repr=False)
    credential_key: str = field(default="", repr=False)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Self:
        token, actor = telegram_identity(env)
        raw_url = env.get("ESHOPI_DATABASE_URL", "")
        url = database_url(raw_url)
        password = url.password or ""
        return cls(
            token,
            actor,
            url,
            (token, raw_url, password, quote(password, safe="")),
            env.get(KEY_ENV, ""),
        )


class WorkerStore(ExecutionStore, Protocol):
    async def recover(self, identity: WorkerIdentity) -> int: ...
    async def materialize(self, identity: WorkerIdentity) -> int: ...


async def run_worker(
    store: WorkerStore,
    identity: WorkerIdentity,
    handlers: Mapping[str, Handler],
    stop: asyncio.Event,
    preparations: Mapping[str, Preparation] | None = None,
) -> None:
    while not stop.is_set():
        try:
            recovered = await store.recover(identity)
            if stop.is_set():
                break
            materialized = await store.materialize(identity)
            executed = await execute_one(store, identity, handlers, stop, preparations)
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
        cipher = None
        if settings.credential_key:
            try:
                cipher = CredentialCipher(settings.credential_key)
            except CredentialError:
                LOG.warning("operation=credential_configuration result=invalid_key")
        # Bot initialization resolves the bot identity and never starts Telegram polling.
        async with (
            Bot(settings.token) as bot,
            PostgresScheduledStore(settings.url, cipher) as store,
        ):
            identity = WorkerIdentity(settings.actor, bot.id)
            sender = TelegramDelivery(bot).send
            protected = (*settings.protected, settings.credential_key)
            handler = reminder_handler(sender, protected)
            LOG.info("actor=%s operation=worker_start result=ready", identity.actor)
            await run_worker(
                store,
                identity,
                {REMINDER: handler, EMAIL_MONITOR: email_handler(sender, protected)},
                stop,
                {EMAIL_MONITOR: email_preparation(store)},
            )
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
                "eshopi_agent.worker.repository",
                "eshopi_agent.worker.execution",
                "eshopi_agent.worker.email_repository",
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
