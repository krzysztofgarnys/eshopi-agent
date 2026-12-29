import asyncio
import json
import logging
from collections.abc import Callable
from typing import cast
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from eshopi_agent.bot.task_confirmation import PREVIEW_MARKER, Origin, PreviewReply
from eshopi_agent.bot.task_management import BAD_CONFIRMATION, TaskManagement
from eshopi_agent.bot.tools import Scope
from eshopi_agent.persistence.conversation.capability_gaps import PostgresCapabilityGaps
from eshopi_agent.shared.tasks import (
    Change,
    Definition,
    Frequency,
    Outcome,
    OutcomeKind,
    Schedule,
    State,
    Task,
    TaskStore,
)
from eshopi_agent.shared.text_generation import (
    FunctionProposal,
    FunctionProposer,
    GenerationFailure,
)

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


def service(
    clock: Callable[[], float] = lambda: 120,
    gaps: PostgresCapabilityGaps | None = None,
) -> tuple[TaskManagement, AsyncMock, AsyncMock]:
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
        clock=clock,
        gaps=gaps,
    )
    return app, provider, store


def ambiguous_tasks() -> tuple[Task, Task]:
    return (
        Task(
            uuid4(),
            Definition("Stock", "First reminder", Schedule(Frequency.INTERVAL, 5)),
            State.ENABLED,
        ),
        Task(
            uuid4(),
            Definition("Stock", "Second reminder", Schedule(Frequency.INTERVAL, 60)),
            State.PAUSED,
        ),
    )


@pytest.mark.parametrize("change", list(Change))
def test_numbered_selection_requires_confirmation_and_preserves_original_operation(
    change: Change,
) -> None:
    app, provider, store = service()
    tasks = ambiguous_tasks()
    provider.propose.return_value = FunctionProposal(
        change.value, '{"selector":"Stock"}'
    )
    store.resolve.side_effect = [tasks, tasks[1]]
    store.change.return_value = Outcome(OutcomeKind.DELETED, tasks[1].id)

    async def scenario() -> None:
        choices = await app.propose(ORIGIN, f"{change.name.lower()} Stock", 1)
        assert f"Which task do you want to {change.name.lower()}?" in choices.text
        assert "1. Stock · Every 5 min · enabled" in choices.text
        assert "2. Stock · Every 60 min · paused" in choices.text
        assert PREVIEW_MARKER not in choices.text
        for scope in (Scope(43, 42, 99), Scope(42, 43, 99), Scope(42, 42, 100)):
            other = Origin(scope, f"telegram:{scope.bot}:{scope.chat}:16", 110)
            assert PREVIEW_MARKER not in (await app.propose(other, "2", 2)).text
        earlier = Origin(SCOPE, "telegram:99:42:14", 101)
        assert PREVIEW_MARKER not in (await app.propose(earlier, "2", 3)).text
        selection = Origin(SCOPE, "telegram:99:42:16", 110)
        preview = await app.propose(selection, "2", 4)
        assert PREVIEW_MARKER in preview.text
        assert str(tasks[1].id) in preview.text
        assert change.value in preview.text
        assert str(tasks[0].id) not in preview.text
        assert PREVIEW_MARKER not in (await app.propose(selection, "2", 5)).text
        store.change.assert_not_awaited()
        await app.confirm(SCOPE, PreviewReply(preview.text, 99, 42), 6)
        assert store.change.await_args.args == (
            SCOPE.actor,
            ORIGIN.delivery_key,
            tasks[1].id,
            change,
        )
        assert store.resolve.await_args.args == (SCOPE.actor, tasks[1].id)

    asyncio.run(scenario())
    provider.propose.assert_awaited_once()
    store.change.assert_awaited_once()


@pytest.mark.parametrize(
    "scenario", ["expired", "invalid_number", "superseded", "missing_task"]
)
def test_selection_rejects_stale_or_invalid_choices(scenario: str) -> None:
    now = 120
    app, provider, store = service(lambda: now)
    tasks = ambiguous_tasks()
    provider.propose.return_value = FunctionProposal(
        "pause_task", '{"selector":"Stock"}'
    )
    store.resolve.side_effect = [tasks, Outcome(OutcomeKind.MISSING)]

    async def exercise() -> None:
        nonlocal now
        await app.propose(ORIGIN, "Pause Stock", 1)
        if scenario == "expired":
            now = 400
        if scenario == "superseded":
            provider.propose.return_value = FunctionProposal("list_tasks", "{}")
            store.list.return_value = ()
            await app.propose(Origin(SCOPE, "telegram:99:42:16", now), "List tasks", 2)
        selection = Origin(SCOPE, "telegram:99:42:17", now)
        reply = await app.propose(
            selection, "9" if scenario == "invalid_number" else "2", 3
        )
        assert PREVIEW_MARKER not in reply.text
        if scenario == "missing_task":
            assert "No reminder matched" in reply.text
            assert store.resolve.await_args.args == (SCOPE.actor, tasks[1].id)
        else:
            store.resolve.assert_awaited_once()
        store.change.assert_not_awaited()

    asyncio.run(exercise())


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
        provider.propose.return_value = FunctionProposal("list_tasks", "{}")
        store.list.return_value = ()
        result = await app.propose(ORIGIN, "List tasks", 5)
        assert "No reminders" in result.text
        store.list.assert_awaited_once_with(SCOPE.actor)
        store.create.assert_not_awaited()
        store.change.assert_not_awaited()
        store.has_receipt.assert_not_awaited()

    asyncio.run(scenario())


def test_existing_workflows_and_inconclusive_requests_bypass_gap_storage() -> None:
    gaps = AsyncMock(spec=PostgresCapabilityGaps)
    app, provider, store = service(gaps=cast(PostgresCapabilityGaps, gaps))

    async def scenario() -> None:
        store.list.return_value = ()
        provider.propose.return_value = FunctionProposal("list_tasks", "{}")
        assert "No reminders" in (await app.propose(ORIGIN, "List tasks", 1)).text
        provider.propose.return_value = FunctionProposal(
            "create_task", json.dumps(CREATION)
        )
        assert (
            PREVIEW_MARKER in (await app.propose(ORIGIN, "Create a reminder", 2)).text
        )
        provider.propose.return_value = FunctionProposal(
            "pause_task", '{"selector":"Missing"}'
        )
        store.resolve.return_value = Outcome(OutcomeKind.MISSING)
        assert (
            PREVIEW_MARKER not in (await app.propose(ORIGIN, "Pause Missing", 3)).text
        )
        for proposal in (
            None,
            FunctionProposal("unknown", "{}"),
            GenerationFailure.TIMEOUT,
        ):
            provider.propose.return_value = proposal
            assert (
                PREVIEW_MARKER
                not in (await app.propose(ORIGIN, "An unclear request", 4)).text
            )
        assert (
            "configuration"
            in (
                await app.propose(
                    ORIGIN, "Please enable AI classification for shop.", 5
                )
            ).text
        )
        denied = Origin(Scope(99, 42, 99), ORIGIN.delivery_key, ORIGIN.received_at)
        assert PREVIEW_MARKER not in (await app.propose(denied, "List tasks", 6)).text
        assert provider.propose.await_count == 6
        gaps.record.assert_not_called()
        store.create.assert_not_awaited()
        store.change.assert_not_awaited()

    asyncio.run(scenario())
