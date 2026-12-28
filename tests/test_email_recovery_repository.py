import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, update

from alembic import command
from eshopi_agent.bot.result_notifications import deliver_one, render_notice
from eshopi_agent.bot.tools import Scope
from eshopi_agent.integrations.imap import FailureKind, MailboxSnapshot
from eshopi_agent.persistence.conversation.result_notifications import (
    PostgresResultNotifications,
)
from eshopi_agent.persistence.email.accounts import PostgresEmailAccounts
from eshopi_agent.persistence.email.monitoring import EmailNotice
from eshopi_agent.persistence.email.monitoring_models import (
    MailboxSyncRow,
    RecoveryEpisodeRow,
)
from eshopi_agent.persistence.tasks.models import (
    GrantRow,
    OccurrenceRow,
    TaskRow,
)
from eshopi_agent.persistence.tasks.scheduling import PostgresScheduledStore
from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.shared.conversation_views import Presentation
from eshopi_agent.shared.tasks import Change, Frequency, OutcomeKind, Schedule, Task
from eshopi_agent.worker.credential_crypto import CredentialCipher
from eshopi_agent.worker.execution import DeliveryResult, ResultKind
from tests.fixtures.credential_store import TEST_KEY, restricted_roles, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.test_email_monitor_repository import due, provision_monitor
from tests.test_scheduled_repository import identity, key, run


@pytest.mark.postgres
@pytest.mark.parametrize(
    "ongoing_outcome", ["delivered", "uncertain", "queued", "in_flight", "scope_lost"]
)
def test_imap_recovery_reuses_occurrence_and_fences_notices(
    ongoing_outcome: str,
) -> None:
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):

        async def scenario() -> None:
            who = identity()
            task = await provision_monitor(url, who, Schedule(Frequency.INTERVAL, 1))
            independent = await provision_monitor(
                url, who, Schedule(Frequency.INTERVAL, 1)
            )
            cipher = CredentialCipher(TEST_KEY)
            notices: list[str] = []

            async def post(scope: Scope, view: Presentation) -> int:
                assert scope == Scope(who.actor, who.actor, who.bot)
                assert not view.buttons and view.view_id is None
                notices.append(view.text)
                return len(notices)

            async with (
                scoped_store(
                    PostgresScheduledStore(url, cipher), url, roles["worker"]
                ) as worker,
                scoped_store(
                    PostgresScheduledStore(url, cipher), url, roles["worker"]
                ) as restarted,
                scoped_store(
                    PostgresResultNotifications(url, replies=False), url, roles["bot"]
                ) as bot,
            ):
                async with worker._session() as session:
                    await due(session, task, 3)
                assert await worker.materialize(who) == 1
                baseline = await worker.claim(who)
                assert baseline is not None
                permit = await worker.prepare_email_read(baseline, who)
                assert permit is not None
                await worker.finish_email_read(
                    baseline, who, permit, MailboxSnapshot(7, 42)
                )
                async with worker._session() as session:
                    await due(session, task, 3)
                assert await worker.materialize(who) == 1
                claim = await worker.claim(who)
                assert claim is not None

                async def force_due() -> None:
                    clock = datetime.now(UTC) - timedelta(seconds=1)
                    async with worker._session.begin() as session:
                        await session.execute(
                            update(OccurrenceRow)
                            .where(OccurrenceRow.id == claim.occurrence_id)
                            .values(ready_at=clock)
                        )
                        await session.execute(
                            update(RecoveryEpisodeRow)
                            .where(RecoveryEpisodeRow.task_id == task)
                            .values(next_retry_at=clock)
                        )

                current = claim
                for index in range(3):
                    request = await worker.prepare_email_read(current, who)
                    assert request is not None and request.cursor.scanned_through == 42
                    await worker.finish_email_read(
                        current, who, request, FailureKind.TEMPORARY
                    )
                    assert not await restarted.claim(who)
                    if index < 2:
                        assert not await deliver_one(bot, who.actor, who.bot, post)
                        await force_due()
                        assigned = await asyncio.gather(
                            restarted.claim(who), worker.claim(who)
                        )
                        retries = [
                            candidate for candidate in assigned if candidate is not None
                        ]
                        assert (
                            len(retries) == 1
                            and retries[0].occurrence_id == claim.occurrence_id
                        )
                        current = retries[0]
                pending = None
                if ongoing_outcome != "queued":
                    attempts = await asyncio.gather(
                        bot.claim(who.actor, who.bot), bot.claim(who.actor, who.bot)
                    )
                    admitted = [notice for notice in attempts if notice is not None]
                    assert len(admitted) == 1
                    pending = admitted[0]
                    prepared = await bot.prepare(pending, render_notice)
                    assert prepared is not None and "still failing" in prepared.text
                    if ongoing_outcome != "in_flight":
                        assert await bot.finish(
                            pending,
                            "uncertain"
                            if ongoing_outcome == "uncertain"
                            else "delivered",
                            "telegram_unverified"
                            if ongoing_outcome == "uncertain"
                            else None,
                        )

                async with worker._session() as session:
                    await due(session, independent, 3)
                assert await worker.materialize(who) == 1
                healthy = await worker.claim(who)
                assert healthy is not None and healthy.task_id == independent
                request = await worker.prepare_email_read(healthy, who)
                assert request is not None
                await worker.finish_email_read(
                    healthy, who, request, MailboxSnapshot(8, 3)
                )
                async with worker._session.begin() as session:
                    await session.execute(
                        update(OccurrenceRow)
                        .where(OccurrenceRow.id == claim.occurrence_id)
                        .values(due_at=datetime.now(UTC) - timedelta(minutes=27))
                    )
                await force_due()
                resumed = await restarted.claim(who)
                assert (
                    resumed is not None and resumed.occurrence_id == claim.occurrence_id
                )
                request = await restarted.prepare_email_read(resumed, who)
                assert request is not None and request.cursor.scanned_through == 42
                await restarted.finish_email_read(
                    resumed, who, request, MailboxSnapshot(7, 43, (43,))
                )
                dispatch = await restarted.permit(resumed, who, True)
                assert dispatch is not None and isinstance(
                    dispatch.payload, EmailNotice
                )
                assert dispatch.payload.count == 1
                assert await restarted.finish(
                    dispatch,
                    DeliveryResult(ResultKind.DELIVERED, reference="fixture-message"),
                )
                assert not await restarted.permit(resumed, who, True)
                if ongoing_outcome == "queued":
                    assert await deliver_one(bot, who.actor, who.bot, post)
                if ongoing_outcome == "in_flight":
                    assert pending is not None
                    assert not await deliver_one(bot, who.actor, who.bot, post)
                    assert await bot.finish(pending, "delivered", None, 123)
                if ongoing_outcome == "scope_lost":
                    async with scoped_store(
                        PostgresTaskStore(url), url, roles["bot"]
                    ) as tasks:
                        assert (
                            await tasks.change(who.actor, key(), task, Change.PAUSE)
                        ).kind == OutcomeKind.UPDATED
                assert await deliver_one(bot, who.actor, who.bot, post)
                assert not await deliver_one(bot, who.actor, who.bot, post)
                assert len(notices) == (
                    1 if ongoing_outcome in {"delivered", "in_flight"} else 0
                )
                if notices:
                    assert "recovered" in notices[0]
                async with worker._session() as session:
                    cursor = await session.get(MailboxSyncRow, task)
                    monitor = await session.get(TaskRow, task)
                    episode = await session.scalar(
                        select(RecoveryEpisodeRow).where(
                            RecoveryEpisodeRow.task_id == task
                        )
                    )
                    assert cursor is not None and cursor.scanned_through == 43
                    assert monitor is not None
                    if ongoing_outcome == "scope_lost":
                        assert monitor.next_due_at is None
                    else:
                        assert monitor.next_due_at is not None
                        assert monitor.next_due_at > datetime.now(UTC)
                    assert episode is not None and episode.state == "recovered"
                    assert episode.failure_count == 3 and episode.retry_count == 3
                    assert (
                        episode.recovered_at is not None
                        and episode.next_retry_at is None
                    )

        run(scenario())


@pytest.mark.postgres
@pytest.mark.parametrize("invalidation", ["pause", "delete", "replace_account"])
def test_scope_invalidation_blocks_active_imap_recovery(invalidation: str) -> None:
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):

        async def scenario() -> None:
            who = identity()
            task = await provision_monitor(url, who, Schedule(Frequency.INTERVAL, 1))
            async with (
                scoped_store(
                    PostgresScheduledStore(url, CredentialCipher(TEST_KEY)),
                    url,
                    roles["worker"],
                ) as worker,
                scoped_store(PostgresTaskStore(url), url, roles["bot"]) as bot,
                scoped_store(
                    PostgresEmailAccounts(url), url, roles["credential_operator"]
                ) as accounts,
            ):
                target = await bot.resolve(who.actor, task)
                assert isinstance(target, Task) and target.definition.email is not None
                async with worker._session() as session:
                    await due(session, task, 3)
                assert await worker.materialize(who) == 1
                claim = await worker.claim(who)
                assert claim is not None
                permit = await worker.prepare_email_read(claim, who)
                assert permit is not None
                await worker.finish_email_read(
                    claim, who, permit, FailureKind.TEMPORARY
                )
                if invalidation == "replace_account":
                    assert await accounts.set_enabled(
                        target.definition.email.alias, False
                    )
                    assert await accounts.set_enabled(
                        target.definition.email.alias, True
                    )
                else:
                    change = Change.PAUSE if invalidation == "pause" else Change.DELETE
                    result = await bot.change(who.actor, key(), task, change)
                    assert result.kind == (
                        OutcomeKind.UPDATED
                        if invalidation == "pause"
                        else OutcomeKind.DELETED
                    )
                await worker.finish_email_read(
                    claim, who, permit, MailboxSnapshot(7, 42)
                )
                async with worker._session.begin() as session:
                    await session.execute(
                        update(OccurrenceRow)
                        .where(
                            OccurrenceRow.id == claim.occurrence_id,
                            OccurrenceRow.status == "retry_wait",
                        )
                        .values(ready_at=datetime.now(UTC) - timedelta(seconds=1))
                    )
                retry = await worker.claim(who)
                if retry is not None:
                    assert await worker.prepare_email_read(retry, who) is None
                await worker.maintain_classifications()
                async with worker._session() as session:
                    assert await session.get(MailboxSyncRow, task) is None
                    episode = await session.scalar(
                        select(RecoveryEpisodeRow).where(
                            RecoveryEpisodeRow.task_id == task
                        )
                    )
                    assert episode is not None and episode.state == "stopped"
                    assert (
                        episode.safe_reason == "scope_denied"
                        and episode.next_retry_at is None
                    )
                assert await worker.materialize(who) == 0
                assert await worker.claim(who) is None

        run(scenario())


@pytest.mark.postgres
def test_recovery_migration_preserves_held_monitor_and_grant() -> None:
    with isolated_database("0009_conversational_replies") as (url, connection, config):
        who = identity()

        async def hold_legacy_monitor() -> None:
            task = await provision_monitor(url, who, Schedule(Frequency.INTERVAL, 1))
            async with scoped_store(PostgresScheduledStore(url), url) as worker:
                async with worker._session.begin() as session:
                    await session.execute(
                        update(TaskRow)
                        .where(TaskRow.id == task)
                        .values(next_due_at=None)
                    )
                    await session.execute(
                        update(GrantRow)
                        .where(GrantRow.task_id == task)
                        .values(
                            held_at=datetime.now(UTC),
                            hold_reason="email_protocol",
                        )
                    )

        run(hold_legacy_monitor())
        before = connection.execute(select(GrantRow.id, GrantRow.held_at)).one()
        connection.commit()
        command.upgrade(config, "head")
        assert connection.execute(select(GrantRow.id, GrantRow.held_at)).one() == before
        assert connection.execute(select(TaskRow.next_due_at)).scalar_one() is None
        assert (
            connection.execute(select(RecoveryEpisodeRow.id)).scalar_one_or_none()
            is None
        )

        async def verify() -> None:
            async with scoped_store(PostgresScheduledStore(url), url) as worker:
                assert await worker.materialize(who) == 0
                assert await worker.claim(who) is None

        run(verify())
