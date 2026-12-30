"""Independent scheduled worker process with a send-only Telegram connection."""

import asyncio
import logging
import os
import signal
import sys
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from time import monotonic
from typing import Protocol, Self
from urllib.parse import quote

from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from telegram import Bot

from eshopi_agent.integrations.openai_classification import OpenAIEmailClassifier
from eshopi_agent.integrations.openai_reply import OpenAIEmailReply
from eshopi_agent.integrations.telegram_delivery import TelegramDelivery
from eshopi_agent.integrations.telegram_identity import telegram_identity
from eshopi_agent.persistence.database import database_url
from eshopi_agent.persistence.email.outbound_execution import PostgresOutboundWorker
from eshopi_agent.persistence.email.reply_execution import PostgresReplyWorker
from eshopi_agent.persistence.tasks.scheduling import PostgresScheduledStore
from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.persistence.workflows.execution import PostgresWorkflowExecution
from eshopi_agent.shared.email_reply import REPLY_ENABLED
from eshopi_agent.shared.tasks import (
    CLASSIFICATION_ENABLED,
    EMAIL_MONITOR,
    REMINDER,
    StoreUnavailable,
)
from eshopi_agent.worker.credential_crypto import (
    KEY_ENV,
    CredentialCipher,
    CredentialError,
)
from eshopi_agent.worker.email_classification import classification_preparation
from eshopi_agent.worker.email_monitor import email_handler, email_preparation
from eshopi_agent.worker.email_reply_service import EmailReplyService
from eshopi_agent.worker.execution import (
    Claim,
    ExecutionStore,
    Handler,
    Preparation,
    WorkerIdentity,
    execute_one,
    reminder_handler,
)
from eshopi_agent.worker.outbound_email_service import LOG as SMTP_LOG
from eshopi_agent.worker.outbound_email_service import OutboundEmailService
from eshopi_agent.workflows.adapters import workflow_handlers
from eshopi_agent.workflows.engine import WorkflowEngine
from eshopi_agent.workflows.skills import WORKFLOW_SKILLS

LOG = logging.getLogger(__name__)
IDLE_SECONDS = 2


def classification_provider_variables(env: Mapping[str, str]) -> tuple[str, str]:
    canonical = ("OPENAI_API_KEY", "OPENAI_MODEL")
    legacy = (
        "ESHOPI_EMAIL_CLASSIFICATION_API_KEY",
        "ESHOPI_EMAIL_CLASSIFICATION_MODEL",
    )
    if not any(env.get(name, "").strip() for name in canonical) and any(
        name in env for name in legacy
    ):
        return legacy
    return canonical


@dataclass(frozen=True)
class WorkerSettings:
    token: str = field(repr=False)
    actor: int
    url: URL = field(repr=False)
    protected: tuple[str, ...] = field(repr=False)
    credential_key: str = field(default="", repr=False)
    classification_enabled: bool = False
    classification_key: str = field(default="", repr=False)
    classification_model: str = field(default="", repr=False)
    reply_enabled: bool = False

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Self:
        token, actor = telegram_identity(env)
        raw_url = env.get("ESHOPI_DATABASE_URL", "")
        url = database_url(raw_url)
        password = url.password or ""
        key_variable, model_variable = classification_provider_variables(env)
        reply_enabled = env.get(REPLY_ENABLED, "").strip().lower() == "true"
        provider_key = env.get(key_variable, "").strip()
        provider_model = env.get(model_variable, "").strip()
        if reply_enabled and (
            not provider_key or not provider_model or not env.get(KEY_ENV, "").strip()
        ):
            raise ValueError(
                "Worker reply drafting requires its protected provider and credential settings."
            )
        return cls(
            token,
            actor,
            url,
            (token, raw_url, password, quote(password, safe="")),
            env.get(KEY_ENV, ""),
            env.get(CLASSIFICATION_ENABLED, "").strip().lower() == "true",
            provider_key,
            provider_model,
            reply_enabled,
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
    maintenance: Callable[[], Awaitable[None]] | None = None,
    outbound: OutboundEmailService | None = None,
    replies: EmailReplyService | None = None,
    retry_classification: Callable[[], Awaitable[bool]] | None = None,
    workflows: WorkflowEngine | None = None,
) -> None:
    maintenance_at = 0.0
    while not stop.is_set():
        try:
            if maintenance is not None and monotonic() >= maintenance_at:
                maintenance_at = monotonic() + 60
                await maintenance()
            recovered = await store.recover(identity)
            if stop.is_set():
                break
            # ## tworzy rekord w scheduled_occurrences, gdy nadejdzie termin wykonania, i aktualizuje tasks.next_due_at.
            materialized = await store.materialize(identity)
            executed = await execute_one(store, identity, handlers, stop, preparations)
            outbound_work = (
                await outbound.run_one(stop)
                if outbound and not stop.is_set()
                else False
            )
            reply_work = (
                await replies.run_one(stop) if replies and not stop.is_set() else False
            )
            classification_work = (
                await retry_classification()
                if retry_classification is not None and not stop.is_set()
                else False
            )
            # A workflow turn recovers one expired claim or advances one eligible step.
            workflow_work = (
                await workflows.run_one(stop)
                if workflows and not stop.is_set()
                else False
            )
            if (
                recovered
                or materialized
                or executed
                or outbound_work
                or reply_work
                or classification_work
                or workflow_work
            ):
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
        async with AsyncExitStack() as stack:
            classifier = None
            if settings.classification_enabled:
                if settings.classification_key and settings.classification_model:
                    classifier = await stack.enter_async_context(
                        OpenAIEmailClassifier(
                            settings.classification_key, settings.classification_model
                        )
                    )
                else:
                    LOG.warning(
                        "operation=classification_configuration result=unavailable"
                    )
            # Bot initialization resolves the bot identity and never starts Telegram polling.
            bot = await stack.enter_async_context(Bot(settings.token))
            store = await stack.enter_async_context(
                PostgresScheduledStore(
                    settings.url, cipher, classification_enabled=classifier is not None
                )
            )
            identity = WorkerIdentity(settings.actor, bot.id)
            outbound_store = await stack.enter_async_context(
                PostgresOutboundWorker(settings.url)
            )
            outbound = OutboundEmailService(
                outbound_store, identity.actor, identity.bot, cipher
            )
            sender = TelegramDelivery(bot).send
            protected = (
                *settings.protected,
                settings.credential_key,
                settings.classification_key,
            )
            reply_store = await stack.enter_async_context(
                PostgresReplyWorker(settings.url)
            )

            async def maintain() -> None:
                await store.maintain_classifications()
                try:
                    await reply_store.expire_reply_data()
                except SQLAlchemyError:
                    raise StoreUnavailable from None

            replies = None
            if (
                settings.reply_enabled
                and cipher
                and settings.classification_key
                and settings.classification_model
            ):
                reply_provider = await stack.enter_async_context(
                    OpenAIEmailReply(
                        settings.classification_key, settings.classification_model
                    )
                )
                replies = EmailReplyService(
                    reply_store,
                    reply_provider,
                    cipher,
                    identity.actor,
                    identity.bot,
                    protected,
                )
            discovery = email_preparation(store)
            prepare = (
                classification_preparation(
                    store,
                    discovery,
                    classifier.classify_observed,
                    protected,
                )
                if classifier is not None
                else discovery
            )

            async def no_discovery(claim: Claim, identity: WorkerIdentity) -> None:
                pass

            recovery_prepare = (
                classification_preparation(
                    store,
                    no_discovery,
                    classifier.classify_observed,
                    protected,
                )
                if classifier is not None
                else None
            )

            async def retry_classification() -> bool:
                if recovery_prepare is None:
                    return False
                claim = await store.claim_classification_recovery(identity)
                if claim is None:
                    return False
                try:
                    await recovery_prepare(claim, identity)
                finally:
                    await store.release_classification_recovery(claim)
                return True

            workflow_store = await stack.enter_async_context(
                PostgresWorkflowExecution(settings.url)
            )
            inventory_store = await stack.enter_async_context(
                PostgresTaskStore(settings.url)
            )
            workflows = WorkflowEngine(
                workflow_store,
                identity,
                WORKFLOW_SKILLS,
                workflow_handlers(inventory_store, sender, identity, protected),
                protected,
            )
            LOG.info("actor=%s operation=worker_start result=ready", identity.actor)
            await run_worker(
                store,
                identity,
                {
                    REMINDER: reminder_handler(sender, protected),
                    EMAIL_MONITOR: email_handler(sender, protected),
                },
                stop,
                {EMAIL_MONITOR: prepare},
                maintain,
                outbound,
                replies,
                retry_classification if recovery_prepare is not None else None,
                workflows,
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
                SMTP_LOG.name,
                "eshopi_agent.worker.repository",
                "eshopi_agent.worker.execution",
                "eshopi_agent.worker.email_repository",
                "eshopi_agent.worker.email_reply_service",
                "eshopi_agent.workflows.engine",
                "eshopi_agent.persistence.workflows.execution",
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
