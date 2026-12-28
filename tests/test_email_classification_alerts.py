import asyncio
from unittest.mock import AsyncMock
from uuid import uuid4

from eshopi_agent.persistence.email.monitoring import EmailNotice
from eshopi_agent.shared.tasks import ReminderScope
from eshopi_agent.worker.email_monitor import email_handler
from eshopi_agent.worker.execution import Claim, DeliveryResult, Dispatch, ResultKind


def test_alert_is_bounded_and_routes_to_granted_chat() -> None:
    async def scenario() -> None:
        sender = AsyncMock(
            return_value=DeliveryResult(ResultKind.DELIVERED, reference="1")
        )
        send = email_handler(sender)
        claim = Claim(uuid4(), uuid4(), "email_monitor", 42, uuid4())
        scope = ReminderScope(42, 17, 91)
        notice = EmailNotice("shop", 2, "shop: Important 1 | Requires response 1")
        dispatch = Dispatch(claim, scope, notice, 1, 3.0, uuid4())
        assert (await send(dispatch)).kind == ResultKind.DELIVERED
        sender.assert_awaited_once_with(91, notice.classification_text)
        oversized = Dispatch(
            claim, scope, EmailNotice("shop", 2, "x" * 2001), 1, 3.0, uuid4()
        )
        assert (await send(oversized)).kind == ResultKind.PERMANENT

    asyncio.run(scenario())
