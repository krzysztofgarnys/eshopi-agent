"""Telegram transport and standalone entry point."""

import asyncio
import logging
import os
import re
import sys
from asyncio import sleep
from collections.abc import Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Self
from urllib.parse import quote
from uuid import uuid4

from telegram import Bot, LinkPreviewOptions, Message, Update
from telegram.constants import ChatType
from telegram.error import (
    BadRequest,
    Conflict,
    InvalidToken,
    NetworkError,
    RetryAfter,
    TelegramError,
)

from eshopi_agent.communication import MessageKind, is_authorized, reply_for
from eshopi_agent.conversation import Conversation, LLMSettings
from eshopi_agent.openai_llm import OpenAITextGenerator
from eshopi_agent.task_confirmation import Origin, PreviewReply
from eshopi_agent.task_management import LOG as TASK_LOG
from eshopi_agent.task_management import UNAVAILABLE, TaskManagement
from eshopi_agent.task_repository import PostgresTaskStore, database_url
from eshopi_agent.tools import Scope

LOG = logging.getLogger("eshopi_agent.telegram_bot")


@dataclass(frozen=True)
class BotSettings:
    token: str = field(repr=False)
    authorized_user_id: int
    llm: LLMSettings = field(default_factory=LLMSettings, repr=False)
    tasks_enabled: bool = False
    tasks_database: str = field(default="", repr=False)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Self:
        token = env.get("TELEGRAM_BOT_TOKEN", "")
        user_id = env.get("TELEGRAM_AUTHORIZED_USER_ID", "")
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
            raise ValueError("TELEGRAM_BOT_TOKEN is missing or malformed")
        if not re.fullmatch(r"[0-9]+", user_id):
            raise ValueError(
                "TELEGRAM_AUTHORIZED_USER_ID must be a positive numeric ID"
            )
        try:
            numeric_id = int(user_id)
        except ValueError:
            raise ValueError(
                "TELEGRAM_AUTHORIZED_USER_ID must be a positive numeric ID"
            ) from None
        if numeric_id <= 0:
            raise ValueError(
                "TELEGRAM_AUTHORIZED_USER_ID must be a positive numeric ID"
            )
        return cls(
            token,
            numeric_id,
            LLMSettings.from_env(env),
            env.get("ESHOPI_TASKS_ENABLED", "").strip().lower() == "true",
            env.get("ESHOPI_DATABASE_URL", ""),
        )


@dataclass(frozen=True)
class TaskMode:
    bot_id: int
    service: TaskManagement | None


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.addFilter(lambda record: record.name in {LOG.name, TASK_LOG.name})
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[handler],
        force=True,
    )


def _update_log(
    correlation_id: int | str,
    sender_id: int | None,
    operation: str,
    result: str,
    *,
    level: int = logging.INFO,
) -> None:
    LOG.log(
        level,
        "update=%s actor=%s operation=%s result=%s",
        correlation_id,
        sender_id,
        operation,
        result,
    )


def _same_private_target(
    message: Message, target: int, authorized_user_id: int
) -> bool:
    return (
        message.chat is not None
        and type(message.chat.id) is int
        and message.chat.id == target
        and is_authorized(
            authorized_user_id,
            message.from_user.id if message.from_user is not None else None,
            message.chat.type == ChatType.PRIVATE,
        )
    )


def _preview_reply(message: Message, scope: Scope) -> PreviewReply | None:
    original = message.reply_to_message
    if (
        original is None
        or original.from_user is None
        or original.from_user.id != scope.bot
        or original.chat.id != scope.chat
        or original.chat.type != ChatType.PRIVATE
        or not original.text
        or original.edit_date is not None
        or original.forward_origin is not None
        or message.external_reply is not None
        or message.quote is not None
    ):
        return None
    return PreviewReply(original.text, original.from_user.id, original.chat.id)


async def _task_reply(
    mode: TaskMode,
    message: Message,
    actor: int,
    raw_text: str,
    correlation_id: int | str,
) -> str:
    if (
        mode.service is None
        or message.forward_origin is not None
        or type(message.message_id) is not int
        or not 0 < message.message_id <= 2**63 - 1
        or not isinstance(message.date, datetime)
        or message.date.tzinfo is None
    ):
        _update_log(correlation_id, actor, "tasks", "unavailable")
        return UNAVAILABLE
    scope = Scope(actor, message.chat.id, mode.bot_id)
    if raw_text.strip() == "/confirm":
        return (
            await mode.service.confirm(
                scope, _preview_reply(message, scope), correlation_id
            )
        ).text
    key = f"telegram:{mode.bot_id}:{scope.chat}:{message.message_id}"
    origin = Origin(scope, key, int(message.date.timestamp()))
    return (await mode.service.propose(origin, raw_text, correlation_id)).text


async def handle_update(
    bot: Bot,
    update: Update,
    authorized_user_id: int,
    conversation: Conversation | None = None,
    task_mode: TaskMode | None = None,
) -> None:
    message = update.message
    sender = message.from_user if message is not None else None
    sender_id = sender.id if sender is not None and type(sender.id) is int else None
    chat = message.chat if message is not None else None
    correlation_id = (
        update.update_id if isinstance(update.update_id, int) else uuid4().hex
    )

    if (
        message is None
        or chat is None
        or type(chat.id) is not int
        or chat.id <= 0
        or not is_authorized(
            authorized_user_id, sender_id, chat.type == ChatType.PRIVATE
        )
    ):
        _update_log(correlation_id, sender_id, "authorize", "denied")
        return
    _update_log(correlation_id, sender_id, "authorize", "allowed")

    raw_text = message.text if isinstance(message.text, str) else ""
    text = raw_text.strip()
    supported_command = text == "/start" or (
        task_mode is not None and text == "/confirm"
    )
    if not text or (text.startswith("/") and not supported_command):
        _update_log(correlation_id, sender_id, "reply", "ignored")
        return
    kind: MessageKind = "start" if text == "/start" else "text"
    target = chat.id
    reply = reply_for(kind)
    prepared = None
    task_reply = kind == "text" and task_mode is not None
    if kind == "text" and task_mode is not None:
        assert sender_id is not None
        reply = await _task_reply(
            task_mode, message, sender_id, raw_text, correlation_id
        )
    elif kind == "text" and conversation is not None and conversation.enabled:
        if not _same_private_target(message, target, authorized_user_id):
            _update_log(correlation_id, sender_id, "generate", "denied")
            return
        prepared = await conversation.prepare(target, raw_text)
        reply = prepared.text
        _update_log(correlation_id, sender_id, "generate", prepared.outcome)

    if not _same_private_target(message, target, authorized_user_id):
        _update_log(correlation_id, sender_id, "reply", "denied")
        return
    try:
        if task_reply or (prepared is not None and prepared.turn is not None):
            await bot.send_message(
                chat_id=target,
                text=reply,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
        else:
            await bot.send_message(chat_id=target, text=reply)
    except (InvalidToken, Conflict):
        _update_log(correlation_id, sender_id, "reply", "terminal", level=logging.ERROR)
        raise
    except BadRequest:
        _update_log(
            correlation_id, sender_id, "reply", "rejected", level=logging.WARNING
        )
    except (NetworkError, asyncio.CancelledError) as error:
        _update_log(
            correlation_id, sender_id, "reply", "uncertain", level=logging.WARNING
        )
        if isinstance(error, asyncio.CancelledError):
            raise
    except TelegramError:
        _update_log(correlation_id, sender_id, "reply", "failed", level=logging.WARNING)
    else:
        if conversation is not None and prepared is not None:
            conversation.confirm(target, prepared)
        _update_log(correlation_id, sender_id, "reply", "sent")


async def _poll(
    bot: Bot,
    authorized_user_id: int,
    conversation: Conversation,
    task_mode: TaskMode | None,
) -> None:
    offset: int | None = None
    delay = 1
    while True:
        try:
            updates = await bot.get_updates(
                offset=offset, timeout=25, allowed_updates=["message"]
            )
        except RetryAfter as error:
            wait = error.retry_after
            LOG.warning("operation=poll result=rate_limited")
            await sleep(wait.total_seconds() if isinstance(wait, timedelta) else wait)
            continue
        except BadRequest:
            raise  # This is a NetworkError subclass, but retrying will not fix the request.
        except NetworkError:
            LOG.warning("operation=poll result=transient")
            await sleep(delay)
            delay = min(delay * 2, 30)
            continue

        delay = 1
        for update in sorted(updates, key=lambda item: item.update_id):
            if offset is not None and update.update_id < offset:
                continue
            await handle_update(
                bot, update, authorized_user_id, conversation, task_mode
            )
            offset = update.update_id + 1


async def run(settings: BotSettings) -> int:
    operation = "startup"
    try:
        async with AsyncExitStack() as stack:
            bot = await stack.enter_async_context(Bot(settings.token))
            provider = None
            if settings.llm.enabled and settings.llm.is_valid(settings.token):
                provider = await stack.enter_async_context(
                    OpenAITextGenerator(settings.llm.api_key, settings.llm.model)
                )
            conversation = Conversation(settings.llm, settings.token, provider)
            task_mode = None
            if settings.tasks_enabled:
                task_mode = TaskMode(bot.id, None)
                try:
                    url = database_url(settings.tasks_database)
                except ValueError:
                    LOG.warning(
                        "operation=tasks_startup result=invalid_database_configuration"
                    )
                else:
                    if provider is not None:
                        store = await stack.enter_async_context(PostgresTaskStore(url))
                        task_mode = TaskMode(
                            bot.id,
                            TaskManagement(
                                settings.authorized_user_id,
                                bot.id,
                                provider,
                                store,
                                (
                                    settings.token,
                                    settings.llm.api_key,
                                    settings.tasks_database,
                                    url.password or "",
                                    quote(url.password or "", safe=""),
                                ),
                            ),
                        )
            LOG.info("operation=startup result=ready")
            operation = "poll"
            await _poll(bot, settings.authorized_user_id, conversation, task_mode)
    except TelegramError:
        LOG.error("operation=%s result=terminal", operation)
        return 1
    finally:
        LOG.info("operation=shutdown result=stopped")
    return 0


def main() -> int:
    configure_logging()
    try:
        settings = BotSettings.from_env(os.environ)
    except ValueError as error:
        LOG.error("operation=startup result=invalid_configuration detail=%s", error)
        return 2
    try:
        loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        return asyncio.run(run(settings), loop_factory=loop_factory)
    except KeyboardInterrupt:
        return 0
    except Exception:
        LOG.error("operation=service result=unexpected_failure")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
