import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from eshopi_agent.shared.delivery import DeliveryResult, ResultKind
from eshopi_agent.workflows.adapters import format_counts, notification_handler
from eshopi_agent.workflows.skills import (
    ExecutionContext,
    FormatCountsInputs,
    NotifyInputs,
    Outcome,
)
from tests.test_workflow_import_repository import SCOPE


@pytest.mark.parametrize(
    ("delivery", "outcome"),
    [
        (DeliveryResult(ResultKind.DELIVERED, reference="103"), Outcome.SUCCEEDED),
        (DeliveryResult(ResultKind.PERMANENT), Outcome.FAILED),
        (
            DeliveryResult(ResultKind.TEMPORARY, retry_after=timedelta(seconds=30)),
            Outcome.TRANSIENT_NOT_APPLIED,
        ),
        (DeliveryResult(ResultKind.UNCERTAIN), Outcome.UNCERTAIN),
    ],
)
def test_notifier_passes_only_the_trusted_destination_and_preserves_delivery_evidence(
    delivery: DeliveryResult,
    outcome: Outcome,
) -> None:
    async def verify() -> None:
        sender = AsyncMock(return_value=delivery)
        notify = notification_handler(sender, ("private-token",))
        context = ExecutionContext(
            SCOPE, uuid4(), "notify", 1, uuid4(), datetime.now(UTC)
        )
        inputs = NotifyInputs(text="Stock report")
        result = await notify.invoke(inputs, context)
        sender.assert_awaited_once_with(SCOPE.chat, "Stock report")
        assert result.outcome is outcome
        assert result.provider_reference == delivery.reference
        assert notify.preflight is not None and not notify.preflight(
            NotifyInputs(text="private-token")
        )

    asyncio.run(verify())


def test_generic_formatter_keeps_result_within_telegram_limit() -> None:
    context = ExecutionContext(SCOPE, uuid4(), "summary", 1, uuid4(), datetime.now(UTC))
    result = asyncio.run(
        format_counts(
            FormatCountsInputs(
                title="Stock", sections={"Inventory": {"available": 4, "reserved": 2}}
            ),
            context,
        )
    )
    assert result.outcome is Outcome.SUCCEEDED
    assert result.output == {"text": "Stock\n\nInventory\navailable: 4\nreserved: 2"}
    invalid = asyncio.run(
        format_counts(
            FormatCountsInputs(title="Stock", sections={"Inventory": {"😀" * 2001: 4}}),
            context,
        )
    )
    assert invalid.outcome is Outcome.FAILED
