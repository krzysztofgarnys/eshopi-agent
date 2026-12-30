import asyncio
from typing import cast
from unittest.mock import ANY, AsyncMock
from uuid import uuid4

import pytest

from eshopi_agent.integrations.imap import Endpoint
from eshopi_agent.shared.classification import Reason, Result
from eshopi_agent.shared.email_message import MailContent
from eshopi_agent.shared.tasks import EMAIL_MONITOR, ReminderScope
from eshopi_agent.worker.email_classification import (
    ClassificationStore,
    Work,
    classification_preparation,
)
from eshopi_agent.worker.execution import (
    Claim,
    DeliveryResult,
    Dispatch,
    ResultKind,
    WorkerIdentity,
)
from eshopi_agent.worker.runtime import WorkerSettings, WorkerStore, run_worker
from eshopi_agent.workflows.engine import WorkflowEngine

IDENTITY = WorkerIdentity(1, 2)


def test_no_claim_when_shutdown_is_requested_during_materialization() -> None:
    async def scenario() -> None:
        stop = asyncio.Event()
        store = AsyncMock(spec=WorkerStore)
        store.recover.return_value = 0

        async def materialize(_: WorkerIdentity) -> int:
            stop.set()
            return 16

        store.materialize.side_effect = materialize
        await run_worker(cast(WorkerStore, store), IDENTITY, {}, stop)
        store.recover.assert_awaited_once_with(IDENTITY)
        store.claim.assert_not_awaited()

    asyncio.run(scenario())


def test_shutdown_finishes_the_inflight_send_without_another_claim() -> None:
    async def scenario() -> None:
        stop = asyncio.Event()
        store = AsyncMock(spec=WorkerStore)
        store.recover.return_value = 0
        store.materialize.return_value = 0
        claim = Claim(uuid4(), uuid4(), "reminder", 1, uuid4())
        store.claim.return_value = claim
        store.permit.return_value = Dispatch(
            claim, ReminderScope(1, 2, 3), "private body", 1, 30
        )
        delivered = DeliveryResult(ResultKind.DELIVERED, reference="21")

        async def handler(_: Dispatch) -> DeliveryResult:
            stop.set()
            return delivered

        workflows = AsyncMock(spec=WorkflowEngine)
        await run_worker(
            cast(WorkerStore, store),
            IDENTITY,
            {"reminder": handler},
            stop,
            workflows=cast(WorkflowEngine, workflows),
        )
        workflows.run_one.assert_not_awaited()
        store.finish.assert_awaited_once_with(store.permit.return_value, delivered)
        store.claim.assert_awaited_once()

    asyncio.run(scenario())


@pytest.mark.parametrize("cancel", [True, False], ids=["cancel", "graceful-stop"])
def test_worker_shutdown_during_classification(cancel: bool) -> None:
    async def scenario() -> None:
        stop, submitting, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        store = AsyncMock(spec=WorkerStore)
        store.recover.return_value = store.materialize.return_value = 0
        claim = Claim(uuid4(), uuid4(), EMAIL_MONITOR, 1, uuid4())
        store.claim.return_value = claim
        classifications = AsyncMock(spec=ClassificationStore)
        work = Work(
            uuid4(), 7, 42, Endpoint("inbox.example.test", 993, "user"), "fixture", 25
        )
        classifications.load_classification_work.side_effect = [work, None]
        classifications.record_classification_dispatch.return_value = (
            "Baseline instructions"
        )

        async def model(_: MailContent, budget: float, instructions: str) -> Result:
            submitting.set()
            await release.wait()
            raise RuntimeError("unexpected classifier error")

        prepare = classification_preparation(
            cast(ClassificationStore, classifications),
            AsyncMock(),
            model,
            reader=AsyncMock(return_value=MailContent("Update", "Example update")),
        )
        async with asyncio.timeout(5):
            worker = asyncio.create_task(
                run_worker(
                    cast(WorkerStore, store),
                    IDENTITY,
                    {EMAIL_MONITOR: AsyncMock()},
                    stop,
                    {EMAIL_MONITOR: prepare},
                )
            )
            await submitting.wait()
            if cancel:
                worker.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await worker
                classifications.persist_classification_result.assert_not_awaited()
            else:
                stop.set()
                release.set()
                await worker
                classifications.persist_classification_result.assert_awaited_once_with(
                    claim,
                    IDENTITY,
                    work,
                    Result(reason=Reason.UNCERTAIN, observation=ANY),
                    submitted=True,
                )
        store.claim.assert_awaited_once_with(IDENTITY)
        store.permit.assert_not_awaited()

    asyncio.run(scenario())


def test_worker_settings_are_send_only_and_redact_credentials() -> None:
    password = "test-only-private-password"
    settings = WorkerSettings.from_env(
        {
            "TELEGRAM_BOT_TOKEN": "12345:test-only-private-token",
            "TELEGRAM_AUTHORIZED_USER_ID": "42",
            "ESHOPI_DATABASE_URL": f"postgresql+psycopg://user:{password}@127.0.0.1/worker_test",
        }
    )
    assert settings.actor == 42
    assert password not in repr(settings) and settings.token not in repr(settings)
    with pytest.raises(ValueError, match="missing or malformed"):
        WorkerSettings.from_env({})
