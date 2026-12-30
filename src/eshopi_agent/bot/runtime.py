"""Telegram transport and standalone entry point."""

import asyncio
import logging
import os
import sys
from asyncio import sleep
from collections.abc import Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
from time import time
from typing import Self
from urllib.parse import quote
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError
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

from eshopi_agent.bot.capabilities import REPORT_COMMANDS
from eshopi_agent.bot.communication import (
    MessageKind,
    is_authorized,
    reply_for,
)
from eshopi_agent.bot.conversation import Conversation, LLMSettings
from eshopi_agent.bot.conversational_email_replies import (
    FEEDBACK_COMMENT_PROMPT,
    ConversationalReplies,
)
from eshopi_agent.bot.email_reply_commands import COMMAND as LITERAL_REPLY
from eshopi_agent.bot.email_reply_commands import ReplyCommands
from eshopi_agent.bot.result_notifications import LOG as RESULT_LOG
from eshopi_agent.bot.result_notifications import notification_loop
from eshopi_agent.bot.task_confirmation import (
    WORKFLOW_HEADER,
    WORKFLOW_SCHEDULE_HEADER,
    Origin,
    PreviewReply,
)
from eshopi_agent.bot.task_management import (
    BAD_CONFIRMATION,
    UNAVAILABLE,
    TaskManagement,
    TaskReply,
)
from eshopi_agent.bot.task_management import LOG as TASK_LOG
from eshopi_agent.bot.tools import Scope
from eshopi_agent.bot.workflows import COMMANDS as WORKFLOW_COMMANDS
from eshopi_agent.bot.workflows import LOG as WORKFLOW_LOG
from eshopi_agent.bot.workflows import UNAVAILABLE as WORKFLOWS_UNAVAILABLE
from eshopi_agent.bot.workflows import WorkflowCommands, command_name
from eshopi_agent.integrations.openai_text import OpenAITextGenerator
from eshopi_agent.integrations.telegram_delivery import telegram_poster
from eshopi_agent.integrations.telegram_identity import telegram_identity
from eshopi_agent.persistence.conversation.capability_gaps import PostgresCapabilityGaps
from eshopi_agent.persistence.conversation.context import PostgresConversationContext
from eshopi_agent.persistence.conversation.result_notifications import (
    PostgresResultNotifications,
)
from eshopi_agent.persistence.database import database_url
from eshopi_agent.persistence.email.outbound_queue import PostgresOutboundQueue
from eshopi_agent.persistence.email.reply_store import PostgresReplyRequests
from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.persistence.workflows.runs import PostgresWorkflowRuns
from eshopi_agent.persistence.workflows.schedules import PostgresWorkflowSchedules
from eshopi_agent.shared.conversation_views import (
    CONVERSATIONAL_REPLIES_ENABLED,
    Presentation,
)
from eshopi_agent.shared.email_reply import REPLY_ENABLED
from eshopi_agent.shared.tasks import CLASSIFICATION_ENABLED

LOG = logging.getLogger("eshopi_agent.telegram_bot")


@dataclass(frozen=True)
class BotSettings:
    token: str = field(repr=False)
    authorized_user_id: int
    llm: LLMSettings = field(default_factory=LLMSettings, repr=False)
    tasks_enabled: bool = False
    tasks_database: str = field(default="", repr=False)
    classification_enabled: bool = False
    reply_enabled: bool = False
    conversational_replies: bool = False

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Self:
        token, numeric_id = telegram_identity(env)
        tasks_enabled = env.get("ESHOPI_TASKS_ENABLED", "").strip().lower() == "true"
        reply_enabled = env.get(REPLY_ENABLED, "").strip().lower() == "true"
        conversational = (
            env.get(CONVERSATIONAL_REPLIES_ENABLED, "").strip().lower() == "true"
        )
        if conversational and not reply_enabled:
            raise ValueError("Conversational replies require email reply drafting.")
        if reply_enabled and not tasks_enabled:
            raise ValueError("Bot reply drafting requires task management.")
        return cls(
            token,
            numeric_id,
            LLMSettings.from_env(env),
            tasks_enabled,
            env.get("ESHOPI_DATABASE_URL", ""),
            env.get(CLASSIFICATION_ENABLED, "").strip().lower() == "true",
            reply_enabled,
            conversational,
        )


@dataclass(frozen=True)
class TaskMode:
    bot_id: int
    service: TaskManagement | None
    conversational: ConversationalReplies | None = None
    workflows: WorkflowCommands | None = None


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.addFilter(
        lambda record: (
            record.name in {LOG.name, TASK_LOG.name, RESULT_LOG.name, WORKFLOW_LOG.name}
        )
    )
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
) -> TaskReply:
    command = raw_text.strip()
    replied = message.reply_to_message
    workflow_confirmation = (
        command == "/confirm"
        and replied is not None
        and (replied.text or "").startswith(
            (WORKFLOW_HEADER + "\n", WORKFLOW_SCHEDULE_HEADER + "\n")
        )
    )
    if (
        message.forward_origin is not None
        or type(message.message_id) is not int
        or not 0 < message.message_id <= 2**63 - 1
        or not isinstance(message.date, datetime)
        or message.date.tzinfo is None
    ):
        _update_log(correlation_id, actor, "tasks", "unavailable")
        return TaskReply(BAD_CONFIRMATION if workflow_confirmation else UNAVAILABLE)
    scope = Scope(actor, message.chat.id, mode.bot_id)
    if workflow_confirmation:
        if mode.workflows is None:
            return TaskReply(BAD_CONFIRMATION)
        return await mode.workflows.confirm(
            scope, _preview_reply(message, scope), correlation_id
        )
    key = f"telegram:{mode.bot_id}:{scope.chat}:{message.message_id}"
    origin = Origin(scope, key, int(message.date.timestamp()))
    if command_name(command) in WORKFLOW_COMMANDS:
        if mode.workflows is None:
            return TaskReply(WORKFLOWS_UNAVAILABLE)
        return await mode.workflows.command(origin, command, correlation_id)
    if mode.service is None:
        if command == "/skills":
            return TaskReply("The capability catalog is unavailable right now.")
        if command == "/gaps":
            return TaskReply("Capability gaps are unavailable right now.")
        return TaskReply(UNAVAILABLE)
    if command in REPORT_COMMANDS:
        if message.date.timestamp() <= 0:
            return TaskReply(UNAVAILABLE)
        return await mode.service.capability_report(scope, command)
    if command == "/confirm":
        return await mode.service.confirm(
            scope, _preview_reply(message, scope), correlation_id
        )
    return await mode.service.propose(origin, raw_text, correlation_id)


async def _present(
    bot: Bot,
    flow: ConversationalReplies,
    scope: Scope,
    result: Presentation,
) -> None:
    try:
        async with asyncio.timeout(12):
            message_id = await telegram_poster(bot)(scope, result)
        if result.view_id is not None:
            await flow.context.bind(result.view_id, scope, message_id)
    except (TelegramError, SQLAlchemyError, TimeoutError, ValueError):
        LOG.warning("actor=%s operation=reply_view result=unverified", scope.actor)


async def _callback(
    bot: Bot,
    update: Update,
    authorized_user_id: int,
    mode: TaskMode | None,
) -> None:
    query = update.callback_query
    if (
        query is None
        or mode is None
        or mode.conversational is None
        or mode.service is None
    ):
        return
    message = query.message
    if (
        not isinstance(message, Message)
        or message.chat.id <= 0
        or not is_authorized(
            authorized_user_id,
            query.from_user.id,
            message.chat.type == ChatType.PRIVATE,
        )
        or message.from_user is None
        or message.from_user.id != mode.bot_id
        or message.forward_origin is not None
        or not isinstance(query.data, str)
        or type(update.update_id) is not int
    ):
        return
    scope = Scope(query.from_user.id, message.chat.id, mode.bot_id)
    key = "cb:" + sha256(query.id.encode()).hexdigest()
    result = await mode.conversational.callback(
        Origin(scope, key, int(time())),
        query.data,
        update.update_id,
        message.message_id,
        mode.service.confirmation,
    )
    try:
        await query.answer()
    except TelegramError:
        pass
    await _present(bot, mode.conversational, scope, result)


async def _contextual_text(
    bot: Bot,
    update: Update,
    mode: TaskMode,
    message: Message,
    actor: int,
    raw_text: str,
) -> bool:
    flow, service = mode.conversational, mode.service
    if (
        flow is None
        or service is None
        or raw_text.strip() == "/confirm"
        or LITERAL_REPLY.match(raw_text) is not None
        or message.forward_origin is not None
        or type(message.message_id) is not int
        or not 0 < message.message_id <= 2**63 - 1
        or type(update.update_id) is not int
        or not isinstance(message.date, datetime)
        or message.date.tzinfo is None
    ):
        return False
    scope = Scope(actor, message.chat.id, mode.bot_id)
    origin = Origin(
        scope,
        f"telegram:{mode.bot_id}:{scope.chat}:{message.message_id}",
        int(message.date.timestamp()),
    )
    original = message.reply_to_message
    anchor_id = None
    if original is not None:
        anchor_id = (
            original.message_id if _preview_reply(message, scope) is not None else 0
        )
    result = await flow.text(
        origin,
        raw_text,
        update.update_id,
        anchor_id,
        service.confirmation,
    )
    if result is None:
        return False
    await _present(bot, flow, scope, result)
    return True


async def handle_update(
    bot: Bot,
    update: Update,
    authorized_user_id: int,
    conversation: Conversation | None = None,
    task_mode: TaskMode | None = None,
) -> None:
    if update.callback_query is not None:
        await _callback(bot, update, authorized_user_id, task_mode)
        return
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
    workflow_command = command_name(raw_text) in WORKFLOW_COMMANDS
    if workflow_command and chat.id != sender_id:
        _update_log(correlation_id, sender_id, "workflow_scope", "denied")
        return
    original = message.reply_to_message
    if (
        not workflow_command
        and original is not None
        and original.text in FEEDBACK_COMMENT_PROMPT.values()
        and original.from_user is not None
        and original.from_user.id == (task_mode.bot_id if task_mode else bot.id)
        and original.chat.id == chat.id
    ):
        flow = task_mode.conversational if task_mode else None
        if flow is not None:
            assert sender_id is not None and task_mode is not None
            scope = Scope(sender_id, chat.id, task_mode.bot_id)
            locale = "pl" if original.text == FEEDBACK_COMMENT_PROMPT["pl"] else "en"
            result = (
                await flow.feedback_reply(scope, original.message_id, raw_text, locale)
                if _preview_reply(message, scope) is not None
                and message.forward_origin is None
                else flow.unavailable(locale)
            )
            await _present(bot, flow, scope, result)
        return
    text = raw_text.strip()
    supported_command = text == "/start" or (
        task_mode is not None
        and (text == "/confirm" or text in REPORT_COMMANDS or workflow_command)
    )
    if not text or (text.startswith("/") and not supported_command):
        _update_log(correlation_id, sender_id, "reply", "ignored")
        return
    kind: MessageKind = "start" if text == "/start" else "text"
    target = chat.id
    replies: tuple[str, ...] = (reply_for(kind),)
    prepared = None
    task_reply = kind == "text" and task_mode is not None
    if kind == "text" and task_mode is not None:
        assert sender_id is not None
        # aktualizacja kontekstu rozmowy
        if (
            not workflow_command
            and text not in REPORT_COMMANDS
            and await _contextual_text(
                bot, update, task_mode, message, sender_id, raw_text
            )
        ):
            return
        task_result = await _task_reply(
            task_mode, message, sender_id, raw_text, correlation_id
        )
        replies = (task_result.text, *task_result.followups)
    elif kind == "text" and conversation is not None and conversation.enabled:
        if not _same_private_target(message, target, authorized_user_id):
            _update_log(correlation_id, sender_id, "generate", "denied")
            return
        prepared = await conversation.prepare(target, raw_text)
        replies = (prepared.text,)
        _update_log(correlation_id, sender_id, "generate", prepared.outcome)

    try:
        for reply in replies:
            if not _same_private_target(message, target, authorized_user_id):
                _update_log(correlation_id, sender_id, "reply", "denied")
                return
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
            allowed = (
                ["message", "callback_query"]
                if task_mode and task_mode.conversational
                else ["message"]
            )
            updates = await bot.get_updates(
                offset=offset, timeout=25, allowed_updates=allowed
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
            notices = None
            context = None
            if settings.tasks_enabled:
                task_mode = TaskMode(bot.id, None)
                try:
                    url = database_url(settings.tasks_database)
                except ValueError:
                    LOG.warning(
                        "operation=tasks_startup result=invalid_database_configuration"
                    )
                else:
                    store = await stack.enter_async_context(PostgresTaskStore(url))
                    notices = await stack.enter_async_context(
                        PostgresResultNotifications(
                            url, replies=settings.conversational_replies
                        )
                    )
                    protected = (
                        settings.token,
                        settings.llm.api_key,
                        settings.tasks_database,
                        url.password or "",
                        quote(url.password or "", safe=""),
                    )
                    outbound = await stack.enter_async_context(
                        PostgresOutboundQueue(
                            url, notifications=settings.conversational_replies
                        )
                    )
                    replies = None
                    flow = None
                    if settings.reply_enabled:
                        requests = await stack.enter_async_context(
                            PostgresReplyRequests(
                                url, notifications=settings.conversational_replies
                            )
                        )
                        replies = ReplyCommands(requests, outbound)
                        if settings.conversational_replies:
                            context = await stack.enter_async_context(
                                PostgresConversationContext(url)
                            )
                            flow = ConversationalReplies(
                                context, requests, outbound, protected
                            )
                    gaps = await stack.enter_async_context(PostgresCapabilityGaps(url))
                    workflow_store = await stack.enter_async_context(
                        PostgresWorkflowRuns(url)
                    )
                    workflow_schedules = await stack.enter_async_context(
                        PostgresWorkflowSchedules(url)
                    )
                    tasks = TaskManagement(
                        settings.authorized_user_id,
                        bot.id,
                        provider,
                        store,
                        protected,
                        classification_enabled=settings.classification_enabled,
                        outbound=outbound,
                        replies=replies,
                        gaps=gaps,
                        conversational_replies_enabled=flow is not None,
                    )
                    task_mode = TaskMode(
                        bot.id,
                        tasks,
                        flow,
                        WorkflowCommands(
                            workflow_store, tasks.confirmation, workflow_schedules
                        ),
                    )
            LOG.info("operation=startup result=ready")
            operation = "poll"
            if notices is None:
                await _poll(bot, settings.authorized_user_id, conversation, task_mode)
            else:
                notifier = asyncio.create_task(
                    notification_loop(
                        notices,
                        bot,
                        settings.authorized_user_id,
                        protected,
                        context,
                    )
                )
                try:
                    await _poll(
                        bot, settings.authorized_user_id, conversation, task_mode
                    )
                finally:
                    notifier.cancel()
                    await asyncio.gather(notifier, return_exceptions=True)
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
