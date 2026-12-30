import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.bot.tools import Scope
from eshopi_agent.persistence.email.accounts import PostgresEmailAccounts
from eshopi_agent.persistence.email.outbound_execution import PostgresOutboundWorker
from eshopi_agent.persistence.workflows.execution import PostgresWorkflowExecution
from eshopi_agent.shared.outbound_email import EmailState
from eshopi_agent.worker.execution import WorkerIdentity
from tests.fixtures.credential_store import scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.fixtures.outbound_email import configured_queue
from tests.test_scheduled_repository import run

SCOPE = Scope(100, 101, 102)


@pytest.mark.postgres
def test_fences_recovery_on_either_side_of_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with isolated_database() as (url, connection, _):

        async def scenario() -> None:
            async with (
                configured_queue(url) as (queue, email, cipher),
                scoped_store(PostgresOutboundWorker(url), url) as worker,
            ):
                job = await queue.enqueue(SCOPE, "telegram:102:101:1", email)
                assert job.id is not None
                a, b = await asyncio.gather(
                    worker.claim(SCOPE.actor, SCOPE.bot),
                    worker.claim(SCOPE.actor, SCOPE.bot),
                )
                assert (a is None) != (b is None)
                claim = a or b
                assert claim is not None
                prepared = await worker.prepare(claim, cipher)
                assert prepared is not None and prepared.password == "smtp-fixture"

                def expire_lease() -> None:
                    connection.execute(
                        text("""
                        UPDATE outbound_email_jobs SET lease_until = clock_timestamp() - interval '1 second'
                        WHERE id = :job
                    """),
                        {"job": job.id},
                    )
                    connection.commit()

                expire_lease()
                assert await worker.recover() == 1
                recovered = await worker.claim(SCOPE.actor, SCOPE.bot)
                assert (
                    recovered is not None
                    and recovered.id == claim.id
                    and recovered.token != claim.token
                )
                assert not await worker.permit(claim)
                assert not await worker.finish(
                    claim, "connection_failed", permitted=False
                )

                begin = worker._session.begin
                commits = 0

                @asynccontextmanager
                async def lost_first_commit() -> AsyncIterator[AsyncSession]:
                    nonlocal commits
                    async with begin() as session:
                        yield session
                    commits += 1
                    if commits == 1:
                        raise OperationalError("commit", None, OSError())

                with monkeypatch.context() as patch:
                    patch.setattr(worker._session, "begin", lost_first_commit)
                    assert await worker.permit(recovered)
                assert not await worker.permit(recovered)
                expire_lease()
                async with scoped_store(
                    PostgresWorkflowExecution(url), url
                ) as workflows:
                    assert (
                        await workflows.recover_expired(
                            WorkerIdentity(SCOPE.actor, SCOPE.bot)
                        )
                        is None
                    )
                assert await worker.recover() == 1
                status = (await queue.status(SCOPE, job.id)).status
                assert status is not None and status.state == EmailState.UNCERTAIN
                assert await worker.claim(SCOPE.actor, SCOPE.bot) is None
                assert not await worker.finish(recovered, "accepted", permitted=True)
                assert (
                    connection.scalar(
                        text("SELECT count(*) FROM outbound_email_payloads")
                    )
                    == 0
                )
                assert (
                    connection.scalar(
                        text(
                            "SELECT count(*) FROM outbound_email_attempts WHERE data_permitted_at IS NOT NULL"
                        )
                    )
                    == 1
                )
                connection.commit()

        run(scenario())


@pytest.mark.postgres
def test_revocation_at_permit_and_expiry_cleanup() -> None:
    with isolated_database() as (url, connection, _):

        async def scenario() -> None:
            async with (
                configured_queue(url) as (queue, email, cipher),
                scoped_store(PostgresOutboundWorker(url), url) as worker,
                scoped_store(PostgresEmailAccounts(url), url) as accounts,
            ):
                revoked = await queue.enqueue(SCOPE, "telegram:102:101:1", email)
                expired = await queue.enqueue(SCOPE, "telegram:102:101:2", email)
                assert revoked.id is not None and expired.id is not None
                claim = await worker.claim(SCOPE.actor, SCOPE.bot)
                assert claim is not None and claim.id == revoked.id
                assert await worker.prepare(claim, cipher) is not None
                assert await accounts.set_enabled("outbox", False)
                assert not await worker.permit(claim)
                other = await worker.claim(SCOPE.actor, SCOPE.bot)
                assert other is not None and other.id == expired.id
                result = (await queue.status(SCOPE, revoked.id)).status
                assert result is not None and result.state == EmailState.REVOKED
                connection.execute(
                    text("""
                    UPDATE outbound_email_jobs SET eligible_until = clock_timestamp() - interval '1 second'
                    WHERE id = :job
                """),
                    {"job": expired.id},
                )
                connection.commit()
                assert await worker.recover() == 1
                result = (await queue.status(SCOPE, expired.id)).status
                assert result is not None and result.state == EmailState.EXPIRED
                assert (
                    connection.scalar(
                        text("SELECT count(*) FROM outbound_email_payloads")
                    )
                    == 0
                )
                connection.commit()

        run(scenario())


@pytest.mark.postgres
def test_expiry_runs_in_bounded_batches() -> None:
    with isolated_database() as (url, connection, _):

        async def scenario() -> None:
            async with (
                configured_queue(url) as (queue, email, _),
                scoped_store(PostgresOutboundWorker(url), url) as worker,
            ):
                for number in range(1, 52):
                    queued = await queue.enqueue(
                        SCOPE, f"telegram:102:101:{number}", email
                    )
                    assert queued.id is not None
                connection.execute(
                    text(
                        "UPDATE outbound_email_jobs SET eligible_until = clock_timestamp() - interval '1 second'"
                    )
                )
                connection.commit()
                assert await worker.recover() == 50
                assert (
                    connection.scalar(
                        text("SELECT count(*) FROM outbound_email_payloads")
                    )
                    == 1
                )
                connection.commit()
                assert await worker.recover() == 1
                assert (
                    connection.scalar(
                        text("SELECT count(*) FROM outbound_email_payloads")
                    )
                    == 0
                )
                connection.commit()

        run(scenario())
