import asyncio
from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from telegram import Bot, Chat, Message, MessageOriginHiddenUser, Update, User

from eshopi_agent.bot.capabilities import Capability
from eshopi_agent.bot.runtime import TaskMode, handle_update
from eshopi_agent.bot.task_management import LIST_MESSAGE_LIMIT, TaskManagement
from eshopi_agent.bot.workflows import WorkflowCommands
from eshopi_agent.persistence.conversation.capability_gaps import PostgresCapabilityGaps
from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.shared.tasks import TaskStore
from eshopi_agent.shared.text_generation import FunctionProposer
from tests.test_telegram_bot import ACTOR, update


@pytest.mark.parametrize("with_provider", [True, False])
def test_reports_are_read_only_and_never_call_the_provider(with_provider: bool) -> None:
    async def verify() -> None:
        bot = MagicMock(spec=Bot)
        provider = AsyncMock(spec=FunctionProposer)
        provider.propose.side_effect = AssertionError("provider unavailable")
        gaps = AsyncMock(spec=PostgresCapabilityGaps)
        gaps.counts.return_value = (("email.auto_reply", 2), ("untrusted", 1))
        store = AsyncMock(spec=TaskStore)
        service = TaskManagement(
            ACTOR,
            123,
            cast(FunctionProposer, provider) if with_provider else None,
            cast(TaskStore, store),
            (),
            gaps=cast(PostgresCapabilityGaps, gaps),
        )
        workflows = AsyncMock(spec=WorkflowCommands)
        mode = TaskMode(123, service, workflows=cast(WorkflowCommands, workflows))
        await handle_update(bot, update(1, "/skills"), ACTOR, task_mode=mode)
        skills = bot.send_message.call_args.kwargs["text"]
        assert "Create task - configured" in skills
        assert "approval may be required" in skills
        assert "disabled by configuration" in skills
        assert (
            "Natural-language task interpretation is disabled" in skills
        ) is not with_provider
        gaps.counts.assert_not_called()
        await handle_update(bot, update(2, "/gaps"), ACTOR, task_mode=mode)
        report = bot.send_message.call_args.kwargs["text"]
        assert "Automatic email replies - 2" in report
        assert "Unavailable capability label - 1" in report
        assert "untrusted" not in report
        gaps.counts.assert_awaited_once_with(Scope(ACTOR, ACTOR, 123))
        provider.propose.assert_not_called()
        gaps.record.assert_not_called()
        assert not store.mock_calls
        assert not workflows.mock_calls

    asyncio.run(verify())


def test_exact_commands_and_scope_gates() -> None:
    async def verify() -> None:
        bot = MagicMock(spec=Bot)
        provider = AsyncMock(spec=FunctionProposer)
        gaps = AsyncMock(spec=PostgresCapabilityGaps)
        service = TaskManagement(
            ACTOR,
            123,
            cast(FunctionProposer, provider),
            cast(TaskStore, AsyncMock(spec=TaskStore)),
            (),
            gaps=cast(PostgresCapabilityGaps, gaps),
        )
        mode = TaskMode(123, service)
        for text in ("/gaps now", "/skills@my_bot", "/GAPS"):
            await handle_update(bot, update(1, text), ACTOR, task_mode=mode)
        await handle_update(bot, update(2, "/gaps"), ACTOR)
        await handle_update(
            bot, update(3, "/gaps", sender_id=999), ACTOR, task_mode=mode
        )
        await handle_update(
            bot, update(4, "/skills", chat_type="group"), ACTOR, task_mode=mode
        )
        assert (
            "unavailable"
            in (await service.capability_report(Scope(ACTOR, ACTOR, 999), "/gaps")).text
        )
        bot.send_message.assert_not_called()
        now = datetime.now(UTC)
        scope_chat = Chat(ACTOR, "private")
        sender = User(ACTOR, "Synthetic Operator", False)
        for message in (
            Message(
                5,
                now,
                scope_chat,
                from_user=sender,
                text="/gaps",
                forward_origin=MessageOriginHiddenUser(now, "Synthetic Sender"),
            ),
            Message(
                6,
                datetime.fromtimestamp(0, UTC),
                scope_chat,
                from_user=sender,
                text="/gaps",
            ),
        ):
            await handle_update(bot, Update(6, message=message), ACTOR, task_mode=mode)
            assert "unavailable" in bot.send_message.call_args.kwargs["text"]
        assert bot.send_message.call_count == 2
        provider.propose.assert_not_called()
        gaps.counts.assert_not_called()

    asyncio.run(verify())


def test_reports_split_complete_rows_and_distinguish_empty_from_unavailable() -> None:
    async def verify() -> None:
        gaps = AsyncMock(spec=PostgresCapabilityGaps)
        service = TaskManagement(
            ACTOR,
            123,
            None,
            cast(TaskStore, AsyncMock(spec=TaskStore)),
            (),
            gaps=cast(PostgresCapabilityGaps, gaps),
        )
        service.capabilities = tuple(
            Capability(f"tool{n}", f"Tool {n}", (), True) for n in range(500)
        )
        scope = Scope(ACTOR, ACTOR, 123)
        catalog = await service.capability_report(scope, "/skills")
        messages = (catalog.text, *catalog.followups)
        assert len(messages) > 1
        assert all(len(message) <= LIST_MESSAGE_LIMIT for message in messages)
        rows = [row for message in messages for row in message.splitlines()[1:]]
        assert rows == [
            "Natural-language task interpretation is disabled or not configured.",
            *(f"Tool {n} - configured" for n in range(500)),
        ]
        gaps.counts.return_value = ()
        assert (
            await service.capability_report(scope, "/gaps")
        ).text == "No capability gaps have been recorded."
        gaps.counts.return_value = None
        assert (
            await service.capability_report(scope, "/gaps")
        ).text == "Capability gaps are unavailable right now."

    asyncio.run(verify())
