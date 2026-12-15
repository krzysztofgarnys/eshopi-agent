import json
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from eshopi_agent.bot.llm import FunctionProposal
from eshopi_agent.bot.task_confirmation import Origin, PreviewReply
from eshopi_agent.bot.task_management import BAD_CONFIRMATION, TaskManagement
from eshopi_agent.bot.tools import Scope
from eshopi_agent.shared.tasks import EmailTarget, Outcome, OutcomeKind, State
from tests.test_scheduled_repository import run


@pytest.mark.parametrize(
    ("phrase", "value", "unit", "minutes"),
    [
        ("every hour", 1, "hours", 60),
        ("every minute", None, "minute", 1),
        ("every minute", None, None, 1),
    ],
)
def test_account_is_resolved_and_signed_before_email_creation(
    phrase: str, value: int | None, unit: str | None, minutes: int
) -> None:
    async def scenario() -> None:
        target = EmailTarget(uuid4(), "shop", 3)
        store = Mock()
        store.email_account = AsyncMock(return_value=target)
        store.has_receipt = AsyncMock(return_value=False)
        store.create = AsyncMock(
            return_value=Outcome(OutcomeKind.CREATED, uuid4(), State.ENABLED)
        )
        arguments = {
            "account": "Shop",
            "frequency": "interval",
            "interval_value": value,
            "interval_unit": unit,
            "weekday": None,
            "local_time": None,
            "time_zone": None,
        }
        proposer = Mock(
            propose=AsyncMock(
                return_value=FunctionProposal(
                    "create_email_monitor", json.dumps(arguments)
                )
            )
        )
        management = TaskManagement(1, 2, proposer, store, (), lambda: 10)
        scope = Scope(1, 1, 2)
        origin = Origin(scope, "telegram:2:1:123", 10)
        ambiguous = await management.propose(origin, "Monitor work hourly", 1)
        assert "Proposed change" not in ambiguous.text
        reply = await management.propose(origin, f"Monitor shop {phrase}", 2)
        assert str(target.id) in reply.text and "read-only" in reply.text
        assert f'"interval_minutes": {minutes}' in reply.text
        store.create.assert_not_awaited()
        denied = await management.confirm(scope, PreviewReply(reply.text, 2, 8), 3)
        assert denied.text == BAD_CONFIRMATION
        saved = await management.confirm(scope, PreviewReply(reply.text, 2, 1), 4)
        assert "Saved" in saved.text
        assert store.create.await_args.kwargs["scope"].email == target
        assert store.create.await_args.args[2].schedule.interval_minutes == minutes
        await management.confirm(scope, PreviewReply(reply.text, 2, 1), 5)
        store.create.assert_awaited_once()

    run(scenario())


@pytest.mark.parametrize(
    ("text", "registered", "feedback"),
    [
        ("Monitor shop every minutes", True, "Specify one schedule"),
        ("Monitor shop every minute or every hour", True, "Specify one schedule"),
        ("Monitor shop every minute", False, "enabled, provisioned email account"),
    ],
)
def test_email_schedule_and_account_feedback_never_previews_invalid_requests(
    text: str, registered: bool, feedback: str
) -> None:
    async def scenario() -> None:
        target = EmailTarget(uuid4(), "shop", 3)
        store = Mock(
            email_account=AsyncMock(return_value=target if registered else None),
            create=AsyncMock(),
        )
        proposer = Mock(
            propose=AsyncMock(
                return_value=FunctionProposal(
                    "create_email_monitor",
                    json.dumps(
                        {
                            "account": "shop",
                            "frequency": "interval",
                            "interval_value": None,
                            "interval_unit": "minute",
                            "weekday": None,
                            "local_time": None,
                            "time_zone": None,
                        }
                    ),
                )
            )
        )
        management = TaskManagement(1, 2, proposer, store, (), lambda: 10)
        reply = await management.propose(
            Origin(Scope(1, 1, 2), "telegram:2:1:123", 10), text, 1
        )
        assert feedback in reply.text
        assert "Proposed change" not in reply.text
        store.create.assert_not_awaited()

    run(scenario())
