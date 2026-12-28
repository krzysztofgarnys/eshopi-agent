import asyncio
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from telegram import Bot
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TimedOut

from eshopi_agent.integrations.telegram_delivery import TelegramDelivery
from eshopi_agent.shared.scheduling import due_slots
from eshopi_agent.shared.tasks import Frequency, ReminderScope, Schedule
from eshopi_agent.worker.execution import (
    Claim,
    DeliveryResult,
    Dispatch,
    ExecutionStore,
    Reason,
    ResultKind,
    WorkerIdentity,
    execute_one,
    next_retry,
    reminder_handler,
)

IDENTITY = WorkerIdentity(1, 2)
SCOPE = ReminderScope(1, 2, 3)


def test_other_handler_uses_same_schedule_route_and_outcome(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    due = datetime(2026, 12, 15, 9, tzinfo=UTC)
    slots = due_slots(Schedule(Frequency.INTERVAL, 5), due, due)
    assert slots.due == due
    claim = Claim(uuid4(), uuid4(), "test_only", IDENTITY.actor, uuid4())
    store = AsyncMock(spec=ExecutionStore)
    store.claim.return_value = claim
    store.permit.return_value = Dispatch(claim, SCOPE, {"private": "do not log"}, 1, 30)
    store.finish.return_value = True
    result = DeliveryResult(ResultKind.DELIVERED, reference="test-1")
    handler = AsyncMock(return_value=result)

    async def scenario() -> None:
        assert await execute_one(
            cast(ExecutionStore, store),
            IDENTITY,
            {"test_only": handler},
            asyncio.Event(),
        )
        handler.assert_awaited_once_with(store.permit.return_value)
        store.permit.assert_awaited_once_with(claim, IDENTITY, True)
        store.finish.assert_awaited_once_with(store.permit.return_value, result)
        store.permit.return_value = None
        assert await execute_one(
            cast(ExecutionStore, store), IDENTITY, {}, asyncio.Event()
        )
        assert store.permit.await_args.args == (claim, IDENTITY, False)
        assert handler.await_count == store.finish.await_count == 1

    asyncio.run(scenario())
    assert str(claim.occurrence_id) in caplog.text and "actor=1" in caplog.text
    assert "do not log" not in caplog.text and "test-1" not in caplog.text


def test_protected_content_is_never_passed_to_the_sender() -> None:
    sender = AsyncMock()
    claim = Claim(uuid4(), uuid4(), "reminder", IDENTITY.actor, uuid4())
    handler = reminder_handler(sender, ("private-token",))

    async def send() -> DeliveryResult:
        return await handler(
            Dispatch(claim, SCOPE, "body contains private-token", 1, 30)
        )

    result = asyncio.run(send())
    assert result == DeliveryResult(ResultKind.PERMANENT, Reason.PROTECTED_CONTENT)
    sender.assert_not_awaited()


@pytest.mark.parametrize(
    ("error", "kind", "reason"),
    [
        (RetryAfter(75), ResultKind.TEMPORARY, Reason.RATE_LIMITED),
        (BadRequest("private fixture"), ResultKind.PERMANENT, Reason.REJECTED),
        (Forbidden("private fixture"), ResultKind.PERMANENT, Reason.REJECTED),
        (
            NetworkError("private fixture"),
            ResultKind.UNCERTAIN,
            Reason.DELIVERY_UNKNOWN,
        ),
        (TimedOut("private fixture"), ResultKind.UNCERTAIN, Reason.DELIVERY_UNKNOWN),
    ],
)
def test_telegram_failure_classification_uses_one_call(
    error: Exception, kind: ResultKind, reason: Reason, caplog: pytest.LogCaptureFixture
) -> None:
    bot = MagicMock(spec=Bot)
    bot.send_message = AsyncMock(side_effect=error)
    result = asyncio.run(TelegramDelivery(bot).send(3, "private fixture"))
    assert result.kind == kind and result.reason == reason
    if isinstance(error, RetryAfter):
        assert result.retry_after == timedelta(seconds=75)
    bot.send_message.assert_awaited_once()
    assert "private fixture" not in caplog.text


def test_acknowledgment_reference_and_retry_deadlines() -> None:
    bot = MagicMock(spec=Bot)
    bot.send_message = AsyncMock(return_value=SimpleNamespace(message_id=7))
    response = asyncio.run(TelegramDelivery(bot).send(3, "demo"))
    assert response == DeliveryResult(ResultKind.DELIVERED, reference="7")
    bot.send_message.assert_awaited_once()
    now = datetime(2026, 12, 15, tzinfo=UTC)
    assert next_retry(now, now, 1, timedelta()) == now + timedelta(seconds=30)
    assert next_retry(now, now, 1, timedelta(seconds=75)) == now + timedelta(seconds=75)
    assert next_retry(now, now, 2, timedelta()) == now + timedelta(minutes=2)
    assert next_retry(now, now, 3, timedelta()) is None
    assert next_retry(now, now + timedelta(minutes=8), 2, timedelta()) is None
