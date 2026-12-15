import asyncio
import json
import logging
from typing import cast
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from eshopi_agent.bot.llm import FunctionProposal, FunctionProposer
from eshopi_agent.bot.task_confirmation import PREVIEW_MARKER, Origin, PreviewReply
from eshopi_agent.bot.task_management import BAD_CONFIRMATION, TaskManagement
from eshopi_agent.bot.tools import Scope
from eshopi_agent.shared.tasks import Outcome, OutcomeKind, Page, State, TaskStore

SCOPE = Scope(42, 42, 99)
ORIGIN = Origin(SCOPE, "telegram:99:42:15", 100)
SECRET = "known-private-token"
CREATION = {
    "name": "Stock check",
    "reminder_text": "Private reminder text",
    "frequency": "daily",
    "interval_value": None,
    "interval_unit": None,
    "weekday": None,
    "local_time": "09:00",
    "time_zone": "UTC",
}


def service() -> tuple[TaskManagement, AsyncMock, AsyncMock]:
    provider = AsyncMock(spec=FunctionProposer)
    store = AsyncMock(spec=TaskStore)
    store.has_receipt.return_value = False
    store.create.return_value = Outcome(OutcomeKind.CREATED, uuid4(), State.ENABLED)
    app = TaskManagement(
        SCOPE.actor,
        SCOPE.bot,
        cast(FunctionProposer, provider),
        cast(TaskStore, store),
        (SECRET,),
        clock=lambda: 120,
    )
    return app, provider, store


@pytest.mark.parametrize(
    "message",
    [
        "Would it be possible to create that?",
        "Do not create a reminder.",
        "Create or delete it?",
    ],
)
def test_misclassified_message_cannot_write_or_consume_confirmation(
    message: str,
) -> None:
    app, provider, store = service()
    provider.propose.return_value = FunctionProposal(
        "create_task", json.dumps(CREATION)
    )

    async def scenario() -> None:
        preview = await app.propose(ORIGIN, message, 1)
        assert PREVIEW_MARKER in preview.text
        store.create.assert_not_awaited()
        store.change.assert_not_awaited()
        assert (await app.confirm(SCOPE, None, 2)).text == BAD_CONFIRMATION
        assert (
            await app.confirm(Scope(42, 43, 99), PreviewReply(preview.text, 99, 42), 3)
        ).text == BAD_CONFIRMATION
        store.create.assert_not_awaited()

    asyncio.run(scenario())
    provider.propose.assert_awaited_once()


@pytest.mark.parametrize(
    "outcome", [OutcomeKind.UNAVAILABLE, OutcomeKind.UNCERTAIN, OutcomeKind.CREATED]
)
def test_confirmation_consumed_even_on_failed_write(
    outcome: OutcomeKind, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="eshopi_agent.task_management")
    app, provider, store = service()
    provider.propose.return_value = FunctionProposal(
        "create_task", json.dumps(CREATION)
    )
    store.create.return_value = Outcome(outcome, uuid4(), State.ENABLED)

    async def scenario() -> None:
        preview = await app.propose(ORIGIN, "Create my Stock check reminder", 1)
        reply = PreviewReply(preview.text, 99, 42)
        first = await app.confirm(SCOPE, reply, 2)
        assert first.text.startswith("Saved:") == (outcome == OutcomeKind.CREATED)
        second = await app.confirm(SCOPE, reply, 3)
        assert second.text == BAD_CONFIRMATION

    asyncio.run(scenario())
    provider.propose.assert_awaited_once()
    store.create.assert_awaited_once()
    assert store.create.await_args.args[:2] == (42, ORIGIN.delivery_key)
    assert "proposal=15" in caplog.text and "actor=42" in caplog.text
    for private in (SECRET, PREVIEW_MARKER, "Private reminder text", "Stock check"):
        assert private not in caplog.text


def test_denial_secrets_invalid_arguments_and_read_only_list() -> None:
    app, provider, store = service()

    async def scenario() -> None:
        bad_origin = Origin(Scope(43, 42, 99), ORIGIN.delivery_key, 100)
        await app.propose(bad_origin, "List", 1)
        await app.propose(ORIGIN, SECRET, 2)
        await app.propose(ORIGIN, PREVIEW_MARKER + "paste", 3)
        provider.propose.assert_not_awaited()
        assert not store.mock_calls
        for proposal in (
            FunctionProposal("unknown", "{}"),
            FunctionProposal("create_task", json.dumps(CREATION | {"weekday": 0})),
            FunctionProposal(
                "create_task", json.dumps(CREATION | {"reminder_text": SECRET})
            ),
        ):
            provider.propose.return_value = proposal
            reply = await app.propose(ORIGIN, "Create reminder", 4)
            assert PREVIEW_MARKER not in reply.text
        provider.propose.return_value = FunctionProposal(
            "list_tasks", '{"after_id":null}'
        )
        store.list.return_value = Page((), False)
        result = await app.propose(ORIGIN, "List tasks", 5)
        assert "No reminders" in result.text
        store.list.assert_awaited_once_with(SCOPE.actor, None)
        store.create.assert_not_awaited()
        store.change.assert_not_awaited()
        store.has_receipt.assert_not_awaited()

    asyncio.run(scenario())
