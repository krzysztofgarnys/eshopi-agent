import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from telegram import Bot, Chat, Message, MessageOriginHiddenUser, Update, User

from eshopi_agent.bot.runtime import TaskMode, handle_update
from eshopi_agent.bot.task_management import BAD_CONFIRMATION, TaskManagement, TaskReply
from eshopi_agent.bot.workflows import WorkflowCommands
from eshopi_agent.persistence.workflows.runs import Admission, PostgresWorkflowRuns
from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.workflows.manual import StartRequest

SCOPE = Scope(41, 41, 71)
NOW = 1_800_000_000


def test_literal_workflow_routes_require_direct_authentic_confirmation() -> None:
    async def verify() -> None:
        tasks = TaskManagement(SCOPE.actor, SCOPE.bot, None, MagicMock(), ())
        now = NOW
        tasks.confirmation._clock = lambda: now
        tasks.capability_report = AsyncMock(return_value=TaskReply("Existing report"))  # type: ignore[method-assign]
        tasks.propose = AsyncMock(side_effect=AssertionError("Model route invoked"))  # type: ignore[method-assign]
        store = MagicMock(spec=PostgresWorkflowRuns)
        store.catalog.return_value = ()
        store.status.return_value = None
        store.prepare.return_value = StartRequest(
            definition_id=uuid4(),
            revision_id=uuid4(),
            slug="stock",
            revision=2,
            actions=[],
        )
        run_id = uuid4()
        store.admit.return_value = Admission("verified", run_id)
        mode = TaskMode(
            SCOPE.bot, tasks, workflows=WorkflowCommands(store, tasks.confirmation)
        )
        bot = MagicMock(spec=Bot)

        async def send(
            number: int,
            text: str,
            reply: Message | None = None,
            *,
            forwarded: bool = False,
            actor: int = SCOPE.actor,
            chat: int = SCOPE.chat,
            chat_type: str = "private",
        ) -> str | None:
            bot.send_message.reset_mock()
            message = Message(
                number,
                datetime.fromtimestamp(NOW, UTC),
                Chat(chat, chat_type),
                from_user=User(actor, "Operator", False),
                text=text,
                reply_to_message=reply,
                forward_origin=MessageOriginHiddenUser(
                    datetime.fromtimestamp(NOW, UTC), "Forwarded"
                )
                if forwarded
                else None,
            )
            await handle_update(
                bot, Update(number, message=message), SCOPE.actor, task_mode=mode
            )
            call = bot.send_message.await_args
            return str(call.kwargs["text"]) if call else None

        def preview(
            text: str, chat: int = SCOPE.chat, sender: int = SCOPE.bot
        ) -> Message:
            return Message(
                80,
                datetime.fromtimestamp(NOW, UTC),
                Chat(chat, "private"),
                from_user=User(sender, "Bot", True),
                text=text,
            )

        assert await send(2, "/workflow_runaway stock@2") is None
        assert await send(3, "/workflow_run stock@2", actor=999) is None
        assert await send(4, "/workflow_run stock@2", chat_type="group") is None
        assert await send(5, "/workflow_run stock@2", chat=99) is None
        assert await send(6, "/workflows") == "No workflows are available."
        assert "unavailable" in (await send(7, f"/workflow_status {run_id}") or "")
        assert await send(8, "/skills") == "Existing report"
        assert await send(9, "/gaps") == "Existing report"
        issued = await send(12, "/workflow_run stock@2")
        assert issued and "stock@2" in issued and "one run" in issued
        store.admit.assert_not_awaited()

        assert await send(13, "/confirm") == BAD_CONFIRMATION
        assert await send(14, "/confirm", preview(issued + "x")) == BAD_CONFIRMATION
        assert (
            await send(15, "/confirm", preview(issued), forwarded=True)
            == BAD_CONFIRMATION
        )
        assert await send(16, "/confirm", preview(issued, chat=333)) == BAD_CONFIRMATION
        assert (
            await send(17, "/confirm", preview(issued, sender=777)) == BAD_CONFIRMATION
        )
        now += 300
        assert await send(18, "/confirm", preview(issued)) == BAD_CONFIRMATION
        now = NOW
        store.admit.assert_not_awaited()

        assert str(run_id) in (await send(19, "/confirm", preview(issued)) or "")
        assert str(run_id) in (await send(20, "/confirm", preview(issued)) or "")
        assert [call.args[1] for call in store.admit.await_args_list] == [
            "telegram:71:41:12"
        ] * 2

    asyncio.run(verify())


def test_manual_assignments_preserve_duplicates_and_do_not_echo_rejections() -> None:
    from eshopi_agent.bot.task_confirmation import Origin

    async def verify() -> None:
        tasks = TaskManagement(SCOPE.actor, SCOPE.bot, None, MagicMock(), ())
        tasks.confirmation._clock = lambda: NOW
        store = MagicMock(spec=PostgresWorkflowRuns)
        store.prepare.return_value = None
        command = WorkflowCommands(store, tasks.confirmation)
        reply = await command.command(
            Origin(SCOPE, "telegram:71:41:11", NOW),
            "/workflow_run stock@1 mailbox=shop mailbox=unsafe-private",
            11,
        )
        assert "unsafe-private" not in reply.text
        store.prepare.assert_awaited_once_with(
            SCOPE, "stock", 1, ["mailbox=shop", "mailbox=unsafe-private"]
        )

    asyncio.run(verify())
