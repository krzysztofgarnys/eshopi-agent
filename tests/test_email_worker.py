import asyncio
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from eshopi_agent.shared.tasks import EMAIL_MONITOR
from eshopi_agent.worker.email_imap import Endpoint, MailboxSnapshot, ReadCursor
from eshopi_agent.worker.email_monitor import email_preparation
from eshopi_agent.worker.email_repository import ReadPermit
from eshopi_agent.worker.execution import Claim, WorkerIdentity


def test_email_preparation_uses_only_bound_account_secret() -> None:
    async def scenario() -> None:
        identity = WorkerIdentity(1, 2)
        claim = Claim(uuid4(), uuid4(), EMAIL_MONITOR, 1, uuid4())
        endpoint = Endpoint("shop.example.test", 993, "user", "SHOP")
        permit = ReadPermit(endpoint, ReadCursor(), 0, 25.0)
        store = Mock(
            prepare_email_read=AsyncMock(return_value=permit),
            finish_email_read=AsyncMock(),
        )
        snapshot = MailboxSnapshot(7, 42)
        reader = AsyncMock(return_value=snapshot)
        prepare = email_preparation(
            store,
            {
                "ESHOPI_IMAP_SECRET_SHOP": "shop-fixture",
                "ESHOPI_IMAP_SECRET_OTHER": "other-fixture",
            },
            reader,
        )
        await prepare(claim, identity)
        reader.assert_awaited_once()
        assert reader.await_args is not None
        assert reader.await_args.args[:3] == (endpoint, "shop-fixture", ReadCursor())
        store.finish_email_read.assert_awaited_once_with(
            claim, identity, permit, snapshot
        )
        store.prepare_email_read.return_value = None
        await prepare(claim, WorkerIdentity(3, 2))
        reader.assert_awaited_once()

    asyncio.run(scenario())
