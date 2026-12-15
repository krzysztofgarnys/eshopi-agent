import json
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from eshopi_agent.bot.llm import FunctionProposal
from eshopi_agent.bot.task_confirmation import Origin, PreviewReply
from eshopi_agent.bot.task_management import BAD_CONFIRMATION, TaskManagement
from eshopi_agent.bot.tools import Scope
from eshopi_agent.shared.tasks import EmailTarget, Outcome, OutcomeKind, State
from tests.test_scheduled_repository import run


def test_account_is_resolved_and_signed_before_email_creation() -> None:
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
            "interval_value": 1,
            "interval_unit": "hours",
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
        reply = await management.propose(origin, "Monitor Shop every hour", 2)
        assert str(target.id) in reply.text and "read-only" in reply.text
        store.create.assert_not_awaited()
        denied = await management.confirm(scope, PreviewReply(reply.text, 2, 8), 3)
        assert denied.text == BAD_CONFIRMATION
        saved = await management.confirm(scope, PreviewReply(reply.text, 2, 1), 4)
        assert "Saved" in saved.text
        assert store.create.await_args.kwargs["scope"].email == target
        await management.confirm(scope, PreviewReply(reply.text, 2, 1), 5)
        store.create.assert_awaited_once()

    run(scenario())
