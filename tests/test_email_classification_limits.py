import asyncio
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from eshopi_agent.integrations.imap import Endpoint
from eshopi_agent.shared.classification import Category, ModelOutput
from eshopi_agent.shared.email_message import MailContent
from eshopi_agent.worker import email_classification as triage
from eshopi_agent.worker.execution import Claim, WorkerIdentity


def test_deadline_leaves_unprocessed_work_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 0.0

    async def classify(
        content: MailContent, budget: float, instructions: str
    ) -> ModelOutput:
        nonlocal now
        assert budget <= 8 and instructions == "Baseline instructions"
        now = 25.0
        return ModelOutput(category=Category.SPAM, summary=None)

    monkeypatch.setattr(triage, "monotonic", lambda: now)
    store = Mock(
        load_classification_work=AsyncMock(
            return_value=triage.Work(
                uuid4(),
                9,
                3,
                Endpoint("imap.test", 993, "fixture-login"),
                "fixture-password",
                30,
            )
        ),
        record_classification_dispatch=AsyncMock(return_value="Baseline instructions"),
        persist_classification_result=AsyncMock(),
    )
    reader = AsyncMock(return_value=MailContent("Update", "Synthetic message body."))
    prepare = triage.classification_preparation(
        store, AsyncMock(), classify, reader=reader
    )

    async def scenario() -> None:
        await prepare(
            Claim(uuid4(), uuid4(), "email_monitor", 1, uuid4()), WorkerIdentity(1, 2)
        )

    asyncio.run(scenario())
    reader.assert_awaited_once()
    store.record_classification_dispatch.assert_awaited_once()
    store.persist_classification_result.assert_awaited_once()


def test_model_call_count_is_bounded_even_if_more_work_is_available() -> None:
    async def scenario() -> None:
        store = Mock(
            load_classification_work=AsyncMock(
                return_value=triage.Work(
                    uuid4(),
                    9,
                    3,
                    Endpoint("imap.test", 993, "fixture-login"),
                    "fixture-password",
                    30,
                )
            ),
            record_classification_dispatch=AsyncMock(
                return_value="Baseline instructions"
            ),
            persist_classification_result=AsyncMock(),
        )
        reader = AsyncMock(
            return_value=MailContent("Update", "Synthetic message body.")
        )
        model = AsyncMock(
            return_value=ModelOutput(category=Category.SPAM, summary=None)
        )
        prepare = triage.classification_preparation(
            store, AsyncMock(), model, reader=reader
        )
        await prepare(
            Claim(uuid4(), uuid4(), "email_monitor", 1, uuid4()), WorkerIdentity(1, 2)
        )
        assert model.await_count == 5

    asyncio.run(scenario())
