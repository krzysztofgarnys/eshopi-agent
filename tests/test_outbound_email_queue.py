import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.bot.tools import Scope
from eshopi_agent.persistence.email.smtp_profiles import PostgresSmtpProfiles
from eshopi_agent.shared.outbound_email import EmailState
from tests.fixtures.credential_store import scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.fixtures.outbound_email import configured_queue
from tests.test_scheduled_repository import run

SCOPE = Scope(100, 101, 102)


@pytest.mark.postgres
def test_queue_receipt_deduplicates_and_fences_stale_senders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with isolated_database() as (url, _, _):

        async def scenario() -> None:
            async with configured_queue(url) as (queue, email, _):
                first, replay = await asyncio.gather(
                    queue.enqueue(SCOPE, "telegram:102:101:1", email),
                    queue.enqueue(SCOPE, "telegram:102:101:1", email),
                )
                assert first.id is not None and first == replay
                assert (await queue.status(SCOPE, first.id)).status is not None
                for other in (
                    Scope(99, 101, 102),
                    Scope(100, 99, 102),
                    Scope(100, 101, 99),
                ):
                    assert (await queue.status(other, first.id)).status is None
                assert (await queue.status(SCOPE, uuid4())).status is None

                begin = queue._session.begin

                @asynccontextmanager
                async def lost_commit() -> AsyncIterator[AsyncSession]:
                    async with begin() as session:
                        yield session
                    raise OperationalError("commit", None, OSError())

                with monkeypatch.context() as patch:
                    patch.setattr(queue._session, "begin", lost_commit)
                    second = await queue.enqueue(SCOPE, "telegram:102:101:2", email)
                assert second.id is not None and second.id != first.id
                status = (await queue.status(SCOPE, second.id)).status
                assert status is not None and status.state == EmailState.QUEUED

                async with scoped_store(PostgresSmtpProfiles(url), url) as profiles:
                    await profiles.disable("outbox")
                assert (
                    await queue.enqueue(SCOPE, "telegram:102:101:3", email)
                ).outcome == "authorization_changed"

        run(scenario())
