"""Telegram transport and standalone entry point."""

import asyncio
import logging
import os
import re
from asyncio import sleep
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Self
from uuid import uuid4

from telegram import Bot, Update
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

LOG = logging.getLogger("eshopi_agent.telegram_bot")


@dataclass(frozen=True)
class BotSettings:
    token: str = field(repr=False)
    authorized_user_id: int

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
        return cls(token, numeric_id)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.addFilter(lambda record: record.name == LOG.name)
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


async def handle_update(bot: Bot, update: Update, authorized_user_id: int) -> None:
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

    text = message.text.strip() if isinstance(message.text, str) else ""
    if not text or (text.startswith("/") and text != "/start"):
        _update_log(correlation_id, sender_id, "reply", "ignored")
        return
    kind: MessageKind = "start" if text == "/start" else "text"
    target = chat.id
    reply = reply_for(kind)

    # Recheck the bound private destination before the only outbound call.
    if (
        message.chat is None
        or message.chat.id != target
        or not is_authorized(
            authorized_user_id,
            message.from_user.id if message.from_user is not None else None,
            message.chat.type == ChatType.PRIVATE,
        )
    ):
        _update_log(correlation_id, sender_id, "reply", "denied")
        return
    try:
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
        _update_log(correlation_id, sender_id, "reply", "sent")


async def _poll(bot: Bot, authorized_user_id: int) -> None:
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
            await handle_update(bot, update, authorized_user_id)
            offset = update.update_id + 1


async def run(settings: BotSettings) -> int:
    operation = "startup"
    try:
        async with Bot(settings.token) as bot:
            LOG.info("operation=startup result=ready")
            operation = "poll"
            await _poll(bot, settings.authorized_user_id)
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
        return asyncio.run(run(settings))
    except KeyboardInterrupt:
        return 0
    except Exception:
        LOG.error("operation=service result=unexpected_failure")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
