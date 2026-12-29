import asyncio
from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from telegram import Bot, CallbackQuery, Chat, Message, Update, User
from telegram.error import BadRequest

from eshopi_agent.bot import runtime
from eshopi_agent.bot.conversation import Conversation, LLMSettings
from eshopi_agent.bot.conversational_email_replies import (
    FEEDBACK_COMMENT_PROMPT,
    ConversationalReplies,
)
from eshopi_agent.bot.runtime import TaskMode, handle_update
from eshopi_agent.bot.task_confirmation import Confirmation
from eshopi_agent.bot.task_management import TaskManagement
from eshopi_agent.bot.tools import Scope
from eshopi_agent.shared.conversation_views import Presentation


def test_callback_uses_clicker_identity_and_does_not_confirm() -> None:
    async def scenario() -> None:
        bot = MagicMock(spec=Bot)
        bot_user = User(102, "Reply Bot", True)
        chat = Chat(101, "private")
        bot_message = Message(
            10, datetime.now(UTC), chat, from_user=bot_user, text="Draft"
        )
        bot.send_message = AsyncMock(return_value=bot_message)
        bot.answer_callback_query = AsyncMock(return_value=True)
        flow = MagicMock(spec=ConversationalReplies)
        flow.callback = AsyncMock(return_value=Presentation("Selected"))
        service = MagicMock(spec=TaskManagement)
        service.confirmation = Confirmation()
        mode = TaskMode(
            102, cast(TaskManagement, service), cast(ConversationalReplies, flow)
        )

        for update_id, actor in ((1, 999), (2, 100)):
            query = CallbackQuery(
                f"query-{actor}",
                User(actor, "User", False),
                "private-chat",
                message=bot_message,
                data="r11:" + "a" * 32,
            )
            query.set_bot(bot)
            await handle_update(
                bot, Update(update_id, callback_query=query), 100, task_mode=mode
            )

        flow.callback.assert_awaited_once()
        origin = flow.callback.await_args.args[0]
        assert (origin.scope.actor, origin.scope.chat, origin.scope.bot) == (
            100,
            101,
            102,
        )
        service.confirm.assert_not_called()
        bot.send_message.assert_awaited_once()

    asyncio.run(scenario())


def test_poller_finishes_revise_callback_before_fast_followup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        bot = MagicMock(spec=Bot)
        actor = User(100, "Operator", False)
        chat = Chat(101, "private")
        bot_message = Message(
            10,
            datetime.now(UTC),
            chat,
            from_user=User(102, "Reply Bot", True),
            text="Draft",
        )
        callback = Update(
            20,
            callback_query=CallbackQuery(
                "revise",
                actor,
                "private-chat",
                message=bot_message,
                data="r11:" + "a" * 32,
            ),
        )
        followup = Update(
            21,
            message=Message(
                11, datetime.now(UTC), chat, from_user=actor, text="Po polsku, proszę."
            ),
        )
        bot.get_updates = AsyncMock(
            side_effect=[[followup, callback], BadRequest("fixture stop")]
        )
        completed: list[int] = []

        async def handler(
            client: Bot,
            update: Update,
            authorized_user_id: int,
            conversation: Conversation | None,
            task_mode: TaskMode | None,
        ) -> None:
            if update.callback_query is not None:
                await asyncio.sleep(0)
            else:
                assert completed == [20]
            completed.append(update.update_id)

        monkeypatch.setattr(runtime, "handle_update", handler)
        flow = cast(ConversationalReplies, MagicMock(spec=ConversationalReplies))
        with pytest.raises(BadRequest, match="fixture stop"):
            await runtime._poll(
                bot,
                100,
                Conversation(LLMSettings(), "fixture-token", None),
                TaskMode(102, None, flow),
            )
        assert completed == [20, 21]

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "text",
    [
        "/confirm",
        "/skills",
        "/gaps",
        "Send reply draft otherwise",
        "Discard this draft",
    ],
)
def test_feedback_prompt_reply_is_consumed_before_command_routing(text: str) -> None:
    async def scenario() -> None:
        bot = MagicMock(spec=Bot)
        bot.send_message = AsyncMock()
        chat = Chat(101, "private")
        feedback = Message(
            20,
            datetime.now(UTC),
            chat,
            from_user=User(102, "Reply Bot", True),
            text=FEEDBACK_COMMENT_PROMPT["pl"],
        )
        user = Message(
            21,
            datetime.now(UTC),
            chat,
            from_user=User(100, "Operator", False),
            reply_to_message=feedback,
            text=text,
        )
        flow = MagicMock(spec=ConversationalReplies)
        flow.feedback_reply = AsyncMock(return_value=Presentation("Unavailable"))
        service = MagicMock(spec=TaskManagement)
        mode = TaskMode(
            102, cast(TaskManagement, service), cast(ConversationalReplies, flow)
        )
        await handle_update(bot, Update(1, message=user), 100, task_mode=mode)
        flow.feedback_reply.assert_awaited_once_with(
            Scope(100, 101, 102), 20, text, "pl"
        )
        flow.text.assert_not_called()
        service.confirm.assert_not_called()
        service.propose.assert_not_called()
        service.capability_report.assert_not_called()

    asyncio.run(scenario())
