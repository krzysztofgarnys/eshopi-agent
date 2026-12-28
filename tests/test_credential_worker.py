from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import update
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from eshopi_agent.persistence.email.account_models import CredentialRow
from eshopi_agent.persistence.tasks.models import TaskRow
from eshopi_agent.persistence.tasks.scheduling import PostgresScheduledStore
from eshopi_agent.shared.tasks import Frequency, Schedule
from eshopi_agent.worker.credential_crypto import CredentialCipher
from eshopi_agent.worker.email_monitor import email_preparation
from eshopi_agent.worker.execution import WorkerIdentity
from tests.fixtures.credential_store import TEST_KEY
from tests.test_email_monitor_repository import provision_monitor
from tests.test_scheduled_repository import identity, run
from tests.test_scheduled_repository import url as url

pytestmark = pytest.mark.postgres


@pytest.mark.parametrize("failure", ["missing-key", "corrupt", "unauthorized"])
def test_worker_prevents_imap_for_denied_credential_reads(
    url: URL, failure: str
) -> None:
    async def scenario() -> None:
        who = identity()
        task = await provision_monitor(url, who, Schedule(Frequency.INTERVAL, 1))
        engine = create_async_engine(url, hide_parameters=True)
        try:
            async with AsyncSession(engine) as session:
                await session.execute(
                    update(TaskRow)
                    .where(TaskRow.id == task)
                    .values(next_due_at=datetime.now(UTC) - timedelta(seconds=2))
                )
                if failure == "corrupt":
                    account = await session.scalar(
                        TaskRow.__table__.select()
                        .with_only_columns(TaskRow.email_account_id)
                        .where(TaskRow.id == task)
                    )
                    await session.execute(
                        update(CredentialRow)
                        .where(CredentialRow.account_id == account)
                        .values(ciphertext=b"corrupt")
                    )
                await session.commit()
            cipher = None if failure == "missing-key" else CredentialCipher(TEST_KEY)
            async with PostgresScheduledStore(url, cipher) as worker:
                await worker.materialize(who)
                claim = await worker.claim(who)
                assert claim is not None
                authorized = (
                    WorkerIdentity(who.actor, who.bot + 1)
                    if failure == "unauthorized"
                    else who
                )
                reader = AsyncMock()

                async def prepare() -> None:
                    await email_preparation(worker, reader)(claim, authorized)

                await prepare()
                reader.assert_not_awaited()
        finally:
            await engine.dispose()

    run(scenario())
