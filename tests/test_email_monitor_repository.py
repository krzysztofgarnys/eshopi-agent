import asyncio
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    AsyncSessionTransaction,
    create_async_engine,
)

from eshopi_agent.integrations.imap import (
    Endpoint,
    FailureKind,
    ImapFailure,
    MailboxSnapshot,
    ReadCursor,
)
from eshopi_agent.persistence.email.accounts import PostgresEmailAccounts
from eshopi_agent.persistence.email.monitoring_models import (
    MailBatchRow,
    MailboxSyncRow,
    RecoveryEpisodeRow,
)
from eshopi_agent.persistence.tasks.attempt_models import AttemptRow
from eshopi_agent.persistence.tasks.models import (
    OccurrenceRow,
    TaskRow,
)
from eshopi_agent.persistence.tasks.scheduling import PostgresScheduledStore
from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.persistence.workflows.execution import PostgresWorkflowExecution
from eshopi_agent.shared.email_accounts import AccountConfig
from eshopi_agent.shared.tasks import (
    EMAIL_MONITOR,
    Change,
    Definition,
    DeliveryState,
    Frequency,
    OutcomeKind,
    ReminderScope,
    Schedule,
    StoreUnavailable,
)
from eshopi_agent.worker.credential_crypto import CredentialCipher
from eshopi_agent.worker.email_monitor import email_handler, email_preparation
from eshopi_agent.worker.execution import (
    DeliveryResult,
    Reason,
    ResultKind,
    WorkerIdentity,
    execute_one,
)
from tests.fixtures.credential_store import TEST_KEY, scoped_store
from tests.test_scheduled_repository import identity, key, run
from tests.test_scheduled_repository import url as url

pytestmark = pytest.mark.postgres


async def provision_monitor(url: URL, who: WorkerIdentity, frequency: Schedule) -> UUID:
    suffix = uuid4().hex[:12]
    accounts_store, task_store = PostgresEmailAccounts(url), PostgresTaskStore(url)
    accounts_context: AbstractAsyncContextManager[PostgresEmailAccounts]
    task_context: AbstractAsyncContextManager[PostgresTaskStore]
    if "options" in url.query:
        accounts_context = scoped_store(accounts_store, url)
        task_context = scoped_store(task_store, url)
    else:
        accounts_context = accounts_store
        task_context = task_store
    async with accounts_context as accounts, task_context as tasks:
        config = AccountConfig.parse(
            f"shop-{suffix}", f"{suffix}.example.test", None, "user"
        )
        assert await accounts.provision(
            config, "mailbox-test-password", CredentialCipher(TEST_KEY)
        )
        account = await tasks.email_account(config.alias)
        assert account is not None
        scope = ReminderScope(who.actor, who.bot, who.actor, account)
        saved = await tasks.create(
            who.actor,
            key(),
            Definition(config.alias, "", frequency, account),
            scope=scope,
        )
        assert saved.kind == OutcomeKind.CREATED and saved.task_id is not None
        return saved.task_id


async def due(session: AsyncSession, task: UUID, offset: int) -> None:
    await session.execute(
        update(TaskRow)
        .where(TaskRow.id == task)
        .values(next_due_at=datetime.now(UTC) - timedelta(seconds=offset))
    )
    await session.commit()


@pytest.mark.parametrize("recorded", [True, False])
def test_baseline_and_atomic_batch_survive_a_worker_restart(
    url: URL, monkeypatch: pytest.MonkeyPatch, recorded: bool
) -> None:
    async def scenario() -> None:
        who = identity()
        task = await provision_monitor(url, who, Schedule(Frequency.INTERVAL, 1))
        engine = create_async_engine(url)
        try:
            async with (
                AsyncSession(engine) as session,
                PostgresScheduledStore(url, CredentialCipher(TEST_KEY)) as first,
                PostgresScheduledStore(url, CredentialCipher(TEST_KEY)) as second,
            ):
                await due(session, task, 3)
                await first.materialize(who)
                claims = [
                    claim
                    for claim in await asyncio.gather(
                        first.claim(who), second.claim(who)
                    )
                    if claim
                ]
                assert len(claims) == 1
                baseline = claims[0]
                assert baseline.task_type == EMAIL_MONITOR
                request = await first.prepare_email_read(baseline, who)
                assert request is not None
                await first.finish_email_read(
                    baseline, who, request, MailboxSnapshot(7, 3)
                )
                assert await first.permit(baseline, who, True) is None
                assert (
                    await session.get(OccurrenceRow, baseline.occurrence_id)
                ).status == "completed"  # type: ignore[union-attr]
                assert (
                    await session.scalar(
                        select(AttemptRow).where(
                            AttemptRow.occurrence_id == baseline.occurrence_id
                        )
                    )
                    is None
                )
                await due(session, task, 1)
                await first.materialize(who)
                claim = await first.claim(who)
                assert claim is not None
                read = await first.prepare_email_read(claim, who)
                assert read is not None and read.cursor.scanned_through == 3
                snapshot = MailboxSnapshot(7, 5, (4, 5))

                async def interrupted(
                    transaction: AsyncSessionTransaction, *args: object
                ) -> None:
                    if recorded:
                        await transaction.commit()
                    else:
                        await transaction.rollback()
                    raise OperationalError(
                        "commit", None, OSError("injected interruption")
                    )

                with monkeypatch.context() as patch:
                    patch.setattr(AsyncSessionTransaction, "__aexit__", interrupted)
                    with pytest.raises(StoreUnavailable):
                        await first.finish_email_read(claim, who, read, snapshot)
                if not recorded:
                    assert await first.permit(claim, who, True) is None
                    unchanged = await first.prepare_email_read(claim, who)
                    assert (
                        unchanged is not None and unchanged.cursor.scanned_through == 3
                    )
                    await first.finish_email_read(claim, who, unchanged, snapshot)
                await first.finish_email_read(
                    claim, who, read, MailboxSnapshot(7, 6, (6,))
                )
                await session.execute(
                    update(OccurrenceRow)
                    .where(OccurrenceRow.id == claim.occurrence_id)
                    .values(claim_until=datetime.now(UTC) - timedelta(seconds=1))
                )
                await session.commit()
                reclaimed = await second.claim(who)
                assert reclaimed is not None and reclaimed.token != claim.token
                assert await second.prepare_email_read(reclaimed, who) is None
                dispatch = await second.permit(reclaimed, who, True)
                assert dispatch is not None and dispatch.batch_id is not None
                assert await first.permit(claim, who, True) is None
                assert await second.finish(
                    dispatch, DeliveryResult(ResultKind.DELIVERED, reference="20")
                )
                stored = await session.get(MailboxSyncRow, task)
                batch = await session.get(MailBatchRow, dispatch.batch_id)
                batch_ids = await session.scalars(
                    select(MailBatchRow.id).where(MailBatchRow.task_id == task)
                )
                assert batch_ids.all() == [dispatch.batch_id]
                assert stored is not None and stored.scanned_through == 5
                assert batch is not None and (
                    batch.status,
                    batch.message_count,
                    batch.pending_uids,
                ) == ("delivered", 2, None)
        finally:
            await engine.dispose()

    run(scenario())


def test_stale_scan_and_namespace_reset_need_current_authority(url: URL) -> None:
    async def scenario() -> None:
        who = identity()
        task = await provision_monitor(url, who, Schedule(Frequency.INTERVAL, 1))
        engine = create_async_engine(url)
        try:
            async with (
                AsyncSession(engine) as session,
                PostgresScheduledStore(url, CredentialCipher(TEST_KEY)) as worker,
                PostgresTaskStore(url) as tasks,
            ):
                await due(session, task, 3)
                await worker.materialize(who)
                old = await worker.claim(who)
                assert old is not None
                old_read = await worker.prepare_email_read(old, who)
                assert old_read is not None
                await session.execute(
                    update(OccurrenceRow)
                    .where(OccurrenceRow.id == old.occurrence_id)
                    .values(claim_until=datetime.now(UTC) - timedelta(seconds=1))
                )
                await session.commit()
                fresh = await worker.claim(who)
                assert fresh is not None and fresh.token != old.token
                await worker.finish_email_read(
                    old, who, old_read, MailboxSnapshot(7, 45)
                )
                assert await session.get(MailboxSyncRow, task) is None
                read = await worker.prepare_email_read(fresh, who)
                assert read is not None
                await worker.finish_email_read(fresh, who, read, MailboxSnapshot(7, 10))
                await due(session, task, 2)
                await worker.materialize(who)
                changed = await worker.claim(who)
                assert changed is not None
                read = await worker.prepare_email_read(changed, who)
                assert read is not None
                await worker.finish_email_read(
                    changed, who, read, MailboxSnapshot(9, 60)
                )
                assert await worker.permit(changed, who, True) is None
                view = await tasks.list(who.actor)
                assert view[0].delivery == DeliveryState.HELD
                target = view[0].definition.email
                assert target is not None and target.reset_uidvalidity == 9
                ordinary = await tasks.email_account(target.alias)
                assert ordinary is not None
                assert (
                    await tasks.change(
                        who.actor,
                        key(),
                        task,
                        Change.RESUME,
                        scope=ReminderScope(who.actor, who.bot, who.actor, ordinary),
                    )
                ).kind == OutcomeKind.SCOPE_CHANGED
                confirmation = ReminderScope(who.actor, who.bot, who.actor, target)
                assert (
                    await tasks.change(
                        who.actor, key(), task, Change.RESUME, scope=confirmation
                    )
                ).kind == OutcomeKind.UPDATED
                await due(session, task, 1)
                await worker.materialize(who)
                fresh = await worker.claim(who)
                assert fresh is not None
                read = await worker.prepare_email_read(fresh, who)
                assert read is not None and read.cursor.reset_uidvalidity == 9
                await worker.finish_email_read(fresh, who, read, MailboxSnapshot(9, 62))
                assert await worker.permit(fresh, who, True) is None
                sync = await session.get(MailboxSyncRow, task)
                assert sync is not None and (
                    sync.uidvalidity,
                    sync.scanned_through,
                ) == (9, 62)
        finally:
            await engine.dispose()

    run(scenario())


def test_email_retry_keeps_batch_and_uncertain_send_is_never_replayed(url: URL) -> None:
    async def scenario() -> None:
        who = identity()
        task = await provision_monitor(url, who, Schedule(Frequency.INTERVAL, 1))
        engine = create_async_engine(url)
        try:
            async with (
                AsyncSession(engine) as session,
                PostgresScheduledStore(url, CredentialCipher(TEST_KEY)) as worker,
                PostgresTaskStore(url) as tasks,
            ):
                for offset, result in (
                    (4, MailboxSnapshot(7, 3)),
                    (3, MailboxSnapshot(7, 4, (4,))),
                ):
                    await due(session, task, offset)
                    await worker.materialize(who)
                    claim = await worker.claim(who)
                    assert claim is not None
                    permit = await worker.prepare_email_read(claim, who)
                    assert permit is not None
                    await worker.finish_email_read(claim, who, permit, result)
                assert claim is not None
                dispatched = await worker.permit(claim, who, True)
                assert dispatched is not None and dispatched.batch_id is not None
                limited = DeliveryResult(ResultKind.TEMPORARY, Reason.RATE_LIMITED)
                assert await worker.finish(dispatched, limited)
                assert (
                    await tasks.change(who.actor, key(), task, Change.PAUSE)
                ).kind == OutcomeKind.UPDATED
                view = await tasks.list(who.actor)
                target = view[0].definition.email
                assert target is not None
                scope = ReminderScope(who.actor, who.bot, who.actor, target)
                assert (
                    await tasks.change(
                        who.actor, key(), task, Change.RESUME, scope=scope
                    )
                ).kind == OutcomeKind.UPDATED
                await session.execute(
                    update(MailBatchRow)
                    .where(MailBatchRow.id == dispatched.batch_id)
                    .values(ready_at=datetime.now(UTC) - timedelta(seconds=1))
                )
                await session.commit()
                await due(session, task, 2)
                await worker.materialize(who)
                claim = await worker.claim(who)
                assert (
                    claim is not None
                    and await worker.prepare_email_read(claim, who) is None
                )
                retry = await worker.permit(claim, who, True)
                assert retry is not None and retry.batch_id == dispatched.batch_id
                await session.execute(
                    update(OccurrenceRow)
                    .where(OccurrenceRow.id == claim.occurrence_id)
                    .values(claim_until=datetime.now(UTC) - timedelta(seconds=1))
                )
                await session.commit()
                async with PostgresWorkflowExecution(url) as workflows:
                    assert await workflows.recover_expired(who) is None
                assert await worker.recover(who) == 1
                assert not await worker.finish(
                    retry, DeliveryResult(ResultKind.DELIVERED, reference="20")
                )
                batch = await session.get(MailBatchRow, retry.batch_id)
                assert batch is not None and (
                    batch.status,
                    batch.attempt_count,
                    batch.pending_uids,
                ) == ("uncertain", 2, None)
                assert (
                    await tasks.change(
                        who.actor, key(), task, Change.RESUME, scope=scope
                    )
                ).kind == OutcomeKind.UPDATED
                await due(session, task, 1)
                await worker.materialize(who)
                claim = await worker.claim(who)
                assert claim is not None
                permit = await worker.prepare_email_read(claim, who)
                assert permit is not None and permit.cursor.scanned_through == 4
                await worker.finish_email_read(
                    claim, who, permit, FailureKind.TEMPORARY
                )
                assert await worker.permit(claim, who, True) is None
        finally:
            await engine.dispose()

    run(scenario())


def test_daily_and_weekly_mailboxes_progress_independently(url: URL) -> None:
    async def scenario() -> None:
        who = identity()
        due_at = (datetime.now(UTC) - timedelta(seconds=45)).replace(
            second=0, microsecond=0
        )
        local = due_at.time()
        daily = await provision_monitor(
            url, who, Schedule(Frequency.DAILY, local_time=local, time_zone="UTC")
        )
        weekly = await provision_monitor(
            url,
            who,
            Schedule(
                Frequency.WEEKLY,
                weekday=due_at.isoweekday(),
                local_time=local,
                time_zone="UTC",
            ),
        )
        engine = create_async_engine(url)
        try:
            async with (
                AsyncSession(engine, expire_on_commit=False) as session,
                PostgresScheduledStore(url, CredentialCipher(TEST_KEY)) as worker,
            ):
                tasks = (
                    await session.scalars(
                        select(TaskRow).where(TaskRow.id.in_((daily, weekly)))
                    )
                ).all()
                healthy = next(task for task in tasks if task.id == weekly)
                assert healthy.email_account_id is not None
                session.add(
                    MailboxSyncRow(
                        task_id=weekly,
                        account_id=healthy.email_account_id,
                        mailbox="INBOX",
                        uidvalidity=7,
                        scanned_through=3,
                        revision=1,
                        updated_at=due_at,
                    )
                )
                await session.execute(
                    update(TaskRow)
                    .where(TaskRow.id.in_((daily, weekly)))
                    .values(next_due_at=due_at)
                )
                await session.commit()
                assert await worker.materialize(who) == 2
                sender = AsyncMock(
                    return_value=DeliveryResult(ResultKind.DELIVERED, reference="20")
                )

                async def reader(
                    endpoint: Endpoint, password: str, cursor: ReadCursor, budget: float
                ) -> MailboxSnapshot:
                    assert password == "mailbox-test-password"
                    if cursor.uidvalidity is None:
                        raise ImapFailure(FailureKind.TEMPORARY)
                    return MailboxSnapshot(7, 5, (4, 5))

                handler = {EMAIL_MONITOR: email_handler(sender)}
                preparation = {EMAIL_MONITOR: email_preparation(worker, reader)}
                for _ in range(2):
                    assert await execute_one(
                        worker, who, handler, asyncio.Event(), preparation
                    )
                sender.assert_awaited_once_with(
                    who.actor, f"{healthy.name}: 2 new emails"
                )
                outcomes = set(
                    (
                        await session.scalars(
                            select(OccurrenceRow.status).where(
                                OccurrenceRow.task_id.in_((daily, weekly))
                            )
                        )
                    ).all()
                )
                assert outcomes == {"retry_wait", "delivered"}
                clock = datetime.now(UTC) - timedelta(seconds=1)
                await session.execute(
                    update(OccurrenceRow)
                    .where(OccurrenceRow.task_id == daily)
                    .values(ready_at=clock)
                )
                await session.execute(
                    update(RecoveryEpisodeRow)
                    .where(RecoveryEpisodeRow.task_id == daily)
                    .values(next_retry_at=clock)
                )
                await session.commit()
                retry = await worker.claim(who)
                assert retry is not None and retry.task_id == daily
                read = await worker.prepare_email_read(retry, who)
                assert read is not None
                await worker.finish_email_read(retry, who, read, MailboxSnapshot(9, 3))
                assert await session.scalar(
                    select(TaskRow.next_due_at).where(TaskRow.id == daily)
                ) == due_at + timedelta(days=1)
                sender.assert_awaited_once()
        finally:
            await engine.dispose()

    run(scenario())


def test_revoking_account_after_read_denies_notification_permit(url: URL) -> None:
    async def scenario() -> None:
        who = identity()
        task = await provision_monitor(url, who, Schedule(Frequency.INTERVAL, 1))
        engine = create_async_engine(url)
        try:
            async with (
                AsyncSession(engine) as session,
                PostgresScheduledStore(url, CredentialCipher(TEST_KEY)) as worker,
                PostgresEmailAccounts(url) as accounts,
            ):
                for offset, result in (
                    (2, MailboxSnapshot(7, 3)),
                    (1, MailboxSnapshot(7, 4, (4,))),
                ):
                    await due(session, task, offset)
                    await worker.materialize(who)
                    claim = await worker.claim(who)
                    assert claim is not None
                    read = await worker.prepare_email_read(claim, who)
                    assert read is not None
                    await worker.finish_email_read(claim, who, read, result)
                assert claim is not None
                stored = await session.get(TaskRow, task)
                assert stored is not None and await accounts.set_enabled(
                    stored.name, False
                )
                assert await worker.permit(claim, who, True) is None
                assert (
                    await session.scalar(
                        select(AttemptRow).where(
                            AttemptRow.occurrence_id == claim.occurrence_id
                        )
                    )
                    is None
                )
                batch = await session.scalar(
                    select(MailBatchRow).where(MailBatchRow.task_id == task)
                )
                assert batch is not None and batch.status == "pending"
        finally:
            await engine.dispose()

    run(scenario())
