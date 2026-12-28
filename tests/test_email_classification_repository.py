from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.engine import URL

from eshopi_agent.integrations.imap import MailboxSnapshot
from eshopi_agent.persistence.email.monitoring import EmailNotice
from eshopi_agent.persistence.email.monitoring_models import (
    EmailClassificationRow,
    MailboxSyncRow,
)
from eshopi_agent.persistence.tasks.models import OccurrenceRow
from eshopi_agent.persistence.tasks.scheduling import PostgresScheduledStore
from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.shared.classification import Category, Reason, Result
from eshopi_agent.shared.tasks import (
    Frequency,
    OutcomeKind,
    ReminderScope,
    Schedule,
    Task,
)
from eshopi_agent.worker.credential_crypto import CredentialCipher
from eshopi_agent.worker.email_classification import Work
from eshopi_agent.worker.execution import DeliveryResult, ResultKind
from tests.fixtures.credential_store import TEST_KEY
from tests.test_email_monitor_repository import due, provision_monitor
from tests.test_scheduled_repository import identity, run
from tests.test_scheduled_repository import url as url

pytestmark = pytest.mark.postgres


@pytest.mark.parametrize("crash_after_intent", [False, True])
def test_pending_work_resumes_and_cursor_never_skips_unqueued_uids(
    url: URL,
    crash_after_intent: bool,
) -> None:
    async def scenario() -> None:
        who = identity()
        task = await provision_monitor(url, who, Schedule(Frequency.INTERVAL, 1))
        async with (
            PostgresTaskStore(url) as bot,
            PostgresScheduledStore(
                url, CredentialCipher(TEST_KEY), classification_enabled=True
            ) as worker,
        ):
            target = await bot.resolve(who.actor, task)
            assert isinstance(target, Task)
            assert target.grant_id is not None and target.definition.email is not None
            email = target.definition.email
            scope = ReminderScope(who.actor, who.bot, who.actor, email)
            stale = await bot.set_classification(
                who.actor, uuid4().hex, task, uuid4(), True, scope
            )
            assert stale.kind == OutcomeKind.SCOPE_CHANGED
            result = await bot.set_classification(
                who.actor, uuid4().hex, task, target.grant_id, True, scope
            )
            assert result.kind == OutcomeKind.UPDATED
            async with worker._session() as session:
                await due(session, task, 3)
            assert await worker.materialize(who) == 1
            baseline = await worker.claim(who)
            assert baseline is not None
            read = await worker.prepare_email_read(baseline, who)
            assert read is not None
            await worker.finish_email_read(baseline, who, read, MailboxSnapshot(7, 42))
            async with worker._session() as session:
                await due(session, task, 3)
            assert await worker.materialize(who) == 1
            claim = await worker.claim(who)
            assert claim is not None
            read = await worker.prepare_email_read(claim, who)
            assert read is not None
            await worker.finish_email_read(
                claim,
                who,
                read,
                MailboxSnapshot(7, 298, (43, 62, 65, 92, 181, 275, 291)),
            )
            work = await worker.load_classification_work(claim, who)
            assert work is not None and work.uid == 43
            assert await worker.record_classification_dispatch(claim, who, work)
            if crash_after_intent:
                async with worker._session.begin() as session:
                    await session.execute(
                        update(OccurrenceRow)
                        .where(OccurrenceRow.id == claim.occurrence_id)
                        .values(
                            claim_until=OccurrenceRow.updated_at - timedelta(seconds=1)
                        )
                    )
            else:
                await worker.persist_classification_result(
                    claim, who, work, Result(Category.SPAM), submitted=True
                )
                # Equivalent to the worker returning early when its processing deadline expires.
                assert await worker.permit(claim, who, True) is None
                async with worker._session.begin() as session:
                    await session.execute(
                        update(OccurrenceRow)
                        .where(OccurrenceRow.id == claim.occurrence_id)
                        .values(
                            ready_at=OccurrenceRow.updated_at - timedelta(seconds=1)
                        )
                    )
            async with worker._session() as session:
                cursor = await session.get(MailboxSyncRow, task)
                assert cursor is not None and cursor.scanned_through == 181
                states = (
                    await session.scalars(
                        select(EmailClassificationRow.status)
                        .where(EmailClassificationRow.task_id == task)
                        .order_by(EmailClassificationRow.uid)
                    )
                ).all()
                expected = "submitting" if crash_after_intent else "classified"
                assert list(states) == [
                    expected,
                    "pending",
                    "pending",
                    "pending",
                    "pending",
                ]
            # Use a new store to model a worker restart.
            async with PostgresScheduledStore(
                url, CredentialCipher(TEST_KEY), classification_enabled=True
            ) as restart:
                resumed = await restart.claim(who)
                assert (
                    resumed is not None and resumed.occurrence_id == claim.occurrence_id
                )
                assert resumed.token != claim.token
                next_work: Work | None = await restart.load_classification_work(
                    resumed, who
                )
                assert next_work is not None and next_work.uid == 62
                if crash_after_intent:
                    async with restart._session() as session:
                        prior = await session.get(
                            EmailClassificationRow, (task, email.id, 7, 43)
                        )
                        assert prior is not None and prior.reason == Reason.UNCERTAIN
                assert not await restart.record_classification_dispatch(
                    claim, who, work
                )
                for category, summary in (
                    (Category.IMPORTANT, "A vendor reports a short delay."),
                    (Category.RESPONSE, "A buyer asks about the revised date."),
                    (Category.INFORMATIONAL, None),
                    (Category.SPAM, None),
                ):
                    item = await restart.load_classification_work(resumed, who)
                    assert item is not None
                    assert await restart.record_classification_dispatch(
                        resumed, who, item
                    )
                    await restart.persist_classification_result(
                        resumed, who, item, Result(category, summary), submitted=True
                    )
                if crash_after_intent:
                    async with restart._session.begin() as session:
                        await session.execute(
                            update(EmailClassificationRow)
                            .where(
                                EmailClassificationRow.task_id == task,
                                EmailClassificationRow.uid == 62,
                            )
                            .values(
                                summary_expires_at=datetime.now(UTC) - timedelta(days=1)
                            )
                        )
                dispatch = await restart.permit(resumed, who, True)
                assert dispatch is not None and dispatch.scope.chat == who.actor
                assert isinstance(dispatch.payload, EmailNotice)
                alert = dispatch.payload.classification_text
                assert alert is not None
                assert alert.count("(AI summary)") == (1 if crash_after_intent else 2)
                assert await restart.finish(
                    dispatch, DeliveryResult(ResultKind.DELIVERED, reference="123")
                )
                async with restart._session() as session:
                    await due(session, task, 3)
                assert await restart.materialize(who) == 1
                following = await restart.claim(who)
                assert following is not None
                next_read = await restart.prepare_email_read(following, who)
                assert next_read is not None and next_read.cursor.scanned_through == 181
                await restart.finish_email_read(
                    following, who, next_read, MailboxSnapshot(7, 298, (275, 291))
                )
                next_item = await restart.load_classification_work(following, who)
                assert next_item is not None and next_item.uid == 275

                selected = await bot.resolve(who.actor, task)
                assert isinstance(selected, Task) and selected.grant_id is not None
                result = await bot.set_classification(
                    who.actor, uuid4().hex, task, selected.grant_id, False, scope
                )
                assert result.kind == OutcomeKind.UPDATED
                assert not await restart.record_classification_dispatch(
                    following, who, next_item
                )
                await restart.maintain_classifications()
                async with restart._session() as session:
                    canceled = await session.get(
                        EmailClassificationRow, (task, email.id, 7, 275)
                    )
                    assert canceled is not None and canceled.status == "canceled"
                    if crash_after_intent:
                        expired = await session.get(
                            EmailClassificationRow, (task, email.id, 7, 62)
                        )
                        assert expired is not None and expired.status == "classified"
                        assert (
                            expired.summary is None and expired.reason == Reason.EXPIRED
                        )

    run(scenario())


def test_pending_count_only_batch_blocks_activation(url: URL) -> None:
    async def scenario() -> None:
        who = identity()
        task = await provision_monitor(url, who, Schedule(Frequency.INTERVAL, 1))
        async with (
            PostgresTaskStore(url) as bot,
            PostgresScheduledStore(
                url, CredentialCipher(TEST_KEY), classification_enabled=True
            ) as worker,
        ):
            target = await bot.resolve(who.actor, task)
            assert isinstance(target, Task) and target.definition.email is not None
            assert target.grant_id is not None
            scope = ReminderScope(
                who.actor, who.bot, who.actor, target.definition.email
            )
            for snapshot in (MailboxSnapshot(17, 40), MailboxSnapshot(17, 41, (41,))):
                async with worker._session() as session:
                    await due(session, task, 3)
                assert await worker.materialize(who) == 1
                claim = await worker.claim(who)
                assert claim is not None
                read = await worker.prepare_email_read(claim, who)
                assert read is not None
                await worker.finish_email_read(claim, who, read, snapshot)
            assert claim is not None
            assert await worker.load_classification_work(claim, who) is None
            blocked = await bot.set_classification(
                who.actor, uuid4().hex, task, target.grant_id, True, scope
            )
            assert blocked.kind == OutcomeKind.CONFLICT
            notice = await worker.permit(claim, who, True)
            assert notice is not None and isinstance(notice.payload, EmailNotice)
            assert notice.payload.classification_text is None
            assert await worker.finish(
                notice, DeliveryResult(ResultKind.DELIVERED, reference="201")
            )
            accepted = await bot.set_classification(
                who.actor, uuid4().hex, task, target.grant_id, True, scope
            )
            assert accepted.kind == OutcomeKind.UPDATED

    run(scenario())
