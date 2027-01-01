import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update

from eshopi_agent.integrations.imap import Endpoint, MailboxSnapshot
from eshopi_agent.integrations.openai_classification import INSTRUCTIONS
from eshopi_agent.persistence.email.classification import (
    apply_item_result,
    mark_item_submitting,
    select_pending_item,
)
from eshopi_agent.persistence.email.monitoring import EmailNotice
from eshopi_agent.persistence.email.monitoring_models import (
    EmailClassificationRow,
    MailBatchRow,
    RecoveryEpisodeRow,
)
from eshopi_agent.persistence.prompts.versions import PromptStore
from eshopi_agent.persistence.tasks.scheduling import PostgresScheduledStore
from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.prompt_ops import verify_activation
from eshopi_agent.shared.classification import Category, Reason, Result
from eshopi_agent.shared.email_execution import ModelObservation, ProviderResult
from eshopi_agent.shared.email_message import MailContent
from eshopi_agent.shared.tasks import (
    EMAIL_MONITOR,
    Frequency,
    OutcomeKind,
    ReminderScope,
    Schedule,
    Task,
)
from eshopi_agent.worker.credential_crypto import CredentialCipher
from eshopi_agent.worker.email_classification import classification_preparation
from eshopi_agent.worker.execution import (
    Claim,
    DeliveryResult,
    Dispatch,
    ResultKind,
    WorkerIdentity,
)
from eshopi_agent.worker.runtime import run_worker
from tests.fixtures.credential_store import TEST_KEY, restricted_roles, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.test_email_monitor_repository import due, provision_monitor
from tests.test_prompt_activation import completed_run
from tests.test_scheduled_repository import identity, run


def claim() -> Claim:
    return Claim(uuid4(), uuid4(), "email_monitor", 1, uuid4())


def test_retry_budget_and_ambiguous_intent() -> None:
    now = datetime.now(UTC)
    item = EmailClassificationRow(status="pending", attempt_count=0)
    owner = claim()
    assert mark_item_submitting(item, owner, now, 1)
    apply_item_result(item, Result(reason=Reason.DEFERRED), now, submitted=True)
    assert item.model_id is None and item.model_duration_ms is None
    assert item.attempt_count == 0 and item.first_attempt_at is None
    assert item.status == "pending" and item.ready_at is None
    assert item.prompt_version_id == 1
    assert mark_item_submitting(item, owner, now, 1)
    apply_item_result(
        item,
        Result(
            reason=Reason.TEMPORARY, observation=ModelObservation("first-model", 10)
        ),
        now,
        submitted=True,
    )
    assert item.model_id == "first-model" and item.model_duration_ms == 10
    assert item.ready_at == now + timedelta(seconds=30)
    assert not mark_item_submitting(item, owner, now + timedelta(seconds=29), 1)
    assert mark_item_submitting(item, owner, now + timedelta(seconds=30), 1)
    assert select_pending_item([item], claim(), now + timedelta(seconds=61)) is None
    assert item.status == "unclassified" and item.reason == Reason.UNCERTAIN
    assert item.model_id is None and item.model_duration_ms is None


def test_provider_delay_cannot_extend_existing_item_retry_window() -> None:
    now = datetime.now(UTC)
    item = EmailClassificationRow(status="pending", attempt_count=0)
    owner = claim()
    assert mark_item_submitting(item, owner, now, 1)
    apply_item_result(
        item,
        Result(reason=Reason.TEMPORARY),
        now,
        submitted=True,
        recovery_due=now + timedelta(minutes=15),
    )
    assert item.status == "unclassified" and item.reason == Reason.EXHAUSTED
    assert (
        item.ready_at is None
        and select_pending_item([item], claim(), now + timedelta(minutes=16)) is None
    )


@pytest.mark.postgres
def test_worker_continues_monitoring_after_unexpected_classifier_error() -> None:
    with isolated_database() as (url, _, _):

        async def scenario() -> None:
            who = identity()
            schedule = Schedule(Frequency.INTERVAL, 1)
            affected = await provision_monitor(url, who, schedule)
            independent = await provision_monitor(url, who, schedule)
            async with (
                scoped_store(PostgresTaskStore(url), url) as bot,
                scoped_store(
                    PostgresScheduledStore(
                        url, CredentialCipher(TEST_KEY), classification_enabled=True
                    ),
                    url,
                ) as worker,
            ):
                target = await bot.resolve(who.actor, affected)
                assert isinstance(target, Task) and target.grant_id is not None
                email = target.definition.email
                assert email is not None
                change = await bot.set_classification(
                    who.actor,
                    uuid4().hex,
                    affected,
                    target.grant_id,
                    True,
                    ReminderScope(who.actor, who.bot, who.actor, email),
                )
                assert change.kind == OutcomeKind.UPDATED

                async def discover(claim: Claim, identity: WorkerIdentity) -> None:
                    read = await worker.prepare_email_read(claim, identity)
                    assert read is not None
                    previous = read.cursor.scanned_through
                    snapshot = (
                        MailboxSnapshot(7, 42)
                        if read.cursor.uidvalidity is None
                        else MailboxSnapshot(7, previous + 1, (previous + 1,))
                    )
                    await worker.finish_email_read(claim, identity, read, snapshot)

                async with worker._session() as session:
                    for monitor in (affected, independent):
                        await due(session, monitor, 3)
                        assert await worker.materialize(who) == 1
                        baseline = await worker.claim(who)
                        assert baseline is not None and baseline.task_id == monitor
                        await discover(baseline, who)
                    await due(session, affected, 3)

                submissions: list[int] = []

                async def read_message(
                    endpoint: Endpoint,
                    password: str,
                    uidvalidity: int,
                    uid: int,
                    budget: float,
                ) -> MailContent:
                    return MailContent(str(uid), "Example update")

                async def model(
                    content: MailContent, budget: float, instructions: str
                ) -> ProviderResult[Result]:
                    uid = int(content.subject)
                    submissions.append(uid)
                    if uid == 43:
                        raise RuntimeError("unexpected classifier error")
                    return ProviderResult(
                        Result(Category.INFORMATIONAL), "reported-classifier"
                    )

                delivered: list[UUID] = []
                subsequent_tasks = iter((independent, affected))
                stop = asyncio.Event()

                async def send(dispatch: Dispatch) -> DeliveryResult:
                    delivered.append(dispatch.claim.task_id)
                    next_task = next(subsequent_tasks, None)
                    if next_task is None:
                        stop.set()
                    else:
                        async with worker._session() as session:
                            await due(session, next_task, 1)
                    return DeliveryResult(
                        ResultKind.DELIVERED, reference="fixture-message"
                    )

                async with asyncio.timeout(10):
                    await run_worker(
                        worker,
                        who,
                        {EMAIL_MONITOR: send},
                        stop,
                        {
                            EMAIL_MONITOR: classification_preparation(
                                worker, discover, model, reader=read_message
                            )
                        },
                    )
                assert delivered == [affected, independent, affected]
                assert submissions == [43, 44]
                assert await worker.claim_classification_recovery(who) is None
                async with worker._session() as session:
                    item = await session.scalar(
                        select(EmailClassificationRow)
                        .filter_by(
                            task_id=affected, account_id=email.id, uidvalidity=7, uid=43
                        )
                        .with_for_update()
                    )
                    assert item is not None
                    assert (item.status, item.reason, item.attempt_count) == (
                        "unclassified",
                        Reason.UNCERTAIN,
                        1,
                    )
                    assert item.ready_at is None and item.attempt_token is None
                    assert item.model_id is None and item.model_duration_ms is not None
                    later = await session.scalar(
                        select(EmailClassificationRow)
                        .filter_by(
                            task_id=affected, account_id=email.id, uidvalidity=7, uid=44
                        )
                        .with_for_update()
                    )
                    assert later is not None and later.model_id == "reported-classifier"
                    assert (
                        later.model_duration_ms is not None
                        and later.model_duration_ms >= 0
                    )
                    assert await session.scalar(select(RecoveryEpisodeRow.id)) is None
                    batches = (
                        await session.execute(
                            select(MailBatchRow.task_id, MailBatchRow.status)
                        )
                    ).all()
                    assert len(batches) == 3 and set(batches) == {
                        (affected, "delivered"),
                        (independent, "delivered"),
                    }

        run(scenario())


@pytest.mark.postgres
def test_classification_recovery_releases_counts_and_never_replays_an_uncertain_item() -> (
    None
):
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):

        async def scenario() -> None:
            who = identity()
            task = await provision_monitor(url, who, Schedule(Frequency.INTERVAL, 1))
            cipher = CredentialCipher(TEST_KEY)
            async with (
                scoped_store(PostgresTaskStore(url), url, roles["bot"]) as bot,
                scoped_store(
                    PostgresScheduledStore(url, cipher, classification_enabled=True),
                    url,
                    roles["worker"],
                ) as worker,
                scoped_store(
                    PostgresScheduledStore(url, cipher, classification_enabled=True),
                    url,
                    roles["worker"],
                ) as restart,
            ):
                target = await bot.resolve(who.actor, task)
                assert isinstance(target, Task) and target.grant_id is not None
                email = target.definition.email
                assert email is not None
                assert (
                    await bot.set_classification(
                        who.actor,
                        uuid4().hex,
                        task,
                        target.grant_id,
                        True,
                        ReminderScope(who.actor, who.bot, who.actor, email),
                    )
                ).kind == OutcomeKind.UPDATED

                async def scan(snapshot: MailboxSnapshot) -> Claim:
                    async with worker._session() as session:
                        await due(session, task, 3)
                    assert await worker.materialize(who) == 1
                    claim = await worker.claim(who)
                    assert claim is not None
                    read = await worker.prepare_email_read(claim, who)
                    assert read is not None
                    await worker.finish_email_read(claim, who, read, snapshot)
                    return claim

                await scan(MailboxSnapshot(7, 42))
                initial = await scan(MailboxSnapshot(7, 45, (43, 44, 45)))
                work = await worker.load_classification_work(initial, who)
                assert work is not None and work.uid == 43
                assert (
                    await worker.record_classification_dispatch(initial, who, work)
                    == INSTRUCTIONS
                )
                assert (
                    await worker.record_classification_dispatch(initial, who, work)
                    is None
                )
                async with worker._session() as session:
                    dispatched = await session.scalar(
                        select(EmailClassificationRow)
                        .filter_by(
                            task_id=task,
                            account_id=email.id,
                            uidvalidity=work.uidvalidity,
                            uid=work.uid,
                        )
                        .with_for_update()
                    )
                    assert dispatched is not None
                    assert dispatched.status == "submitting"
                    assert dispatched.attempt_token == initial.token
                    assert dispatched.prompt_version_id is not None
                    assert dispatched.attempt_count == 1
                await worker.persist_classification_result(
                    initial,
                    who,
                    work,
                    Result(reason=Reason.TEMPORARY, retry_after=timedelta(seconds=100)),
                    submitted=True,
                )
                assert await worker.load_classification_work(initial, who) is None
                message = await worker.permit(initial, who, True)
                assert message is not None and isinstance(message.payload, EmailNotice)
                assert (
                    message.payload.count == 3
                    and message.payload.classification_text is None
                )
                assert await worker.finish(
                    message,
                    DeliveryResult(ResultKind.DELIVERED, reference="fixture-message"),
                )
                assert await restart.claim_classification_recovery(who) is None
                revised = "Classify using the reviewed synthetic instructions."
                async with scoped_store(PromptStore(url), url) as prompts:
                    old_active = (await prompts.inventory("classification"))[
                        "activation_id"
                    ]
                    assert isinstance(old_active, int)
                    await prompts.register(
                        "classification", "synthetic-candidate", revised
                    )
                    baseline_run = await completed_run(prompts, "baseline-v1")
                    candidate_run = await completed_run(prompts, "synthetic-candidate")
                    await prompts.transition(
                        "classification",
                        old_active,
                        evidence=(baseline_run, candidate_run),
                        verify=verify_activation,
                    )
                async with worker._session.begin() as session:
                    episode = await session.scalar(
                        select(RecoveryEpisodeRow).where(
                            RecoveryEpisodeRow.task_id == task,
                            RecoveryEpisodeRow.operation == "classification",
                        )
                    )
                    assert episode is not None and episode.next_retry_at is not None
                    assert episode.next_retry_at - episode.last_failed_at >= timedelta(
                        seconds=100
                    )
                    episode.next_retry_at = datetime.now(UTC) - timedelta(seconds=1)
                    item = await session.scalar(
                        select(EmailClassificationRow)
                        .filter_by(
                            task_id=task, account_id=email.id, uidvalidity=7, uid=43
                        )
                        .with_for_update()
                    )
                    assert item is not None
                    item.ready_at = episode.next_retry_at
                    episode_id = episode.id

                claims = [
                    claim
                    for claim in await asyncio.gather(
                        worker.claim_classification_recovery(who),
                        restart.claim_classification_recovery(who),
                    )
                    if claim is not None
                ]
                assert len(claims) == 1
                recovery = claims[0]
                item_43 = await restart.load_classification_work(recovery, who)
                assert item_43 is not None and item_43.uid == 43
                assert (
                    await restart.record_classification_dispatch(recovery, who, item_43)
                    == INSTRUCTIONS
                )
                async with worker._session.begin() as session:
                    await session.execute(
                        update(RecoveryEpisodeRow)
                        .where(RecoveryEpisodeRow.id == episode_id)
                        .values(lease_until=datetime.now(UTC) - timedelta(seconds=1))
                    )
                recovered = await worker.claim_classification_recovery(who)
                assert recovered is not None and recovered.token != recovery.token
                work = await worker.load_classification_work(recovered, who)
                assert work is not None and work.uid == 44
                await restart.persist_classification_result(
                    recovery, who, item_43, Result(Category.SPAM), submitted=True
                )
                assert (
                    await worker.record_classification_dispatch(recovered, who, work)
                    == revised
                )
                await worker.persist_classification_result(
                    recovered, who, work, Result(Category.SPAM), submitted=True
                )
                assert await restart.claim_classification_recovery(who) is None
                assert await restart.permit(initial, who, True) is None

                normal = await scan(MailboxSnapshot(7, 46, (46,)))
                for expected in (46, 45):
                    work = await restart.load_classification_work(normal, who)
                    assert work is not None and work.uid == expected
                    assert await restart.record_classification_dispatch(
                        normal, who, work
                    )
                    await restart.persist_classification_result(
                        normal, who, work, Result(Category.SPAM), submitted=True
                    )
                message = await restart.permit(normal, who, True)
                assert message is not None and isinstance(message.payload, EmailNotice)
                assert (
                    message.payload.count == 1
                    and message.payload.classification_text is not None
                )
                assert await restart.finish(
                    message,
                    DeliveryResult(ResultKind.DELIVERED, reference="fixture-message"),
                )
                async with worker._session() as session:
                    old = await session.scalar(
                        select(EmailClassificationRow)
                        .filter_by(
                            task_id=task, account_id=email.id, uidvalidity=7, uid=43
                        )
                        .with_for_update()
                    )
                    assert old is not None and old.reason == Reason.UNCERTAIN
                    episode = await session.get(RecoveryEpisodeRow, episode_id)
                    assert episode is not None and episode.state == "recovered"
                    assert episode.retry_count == 2

                permanent = await scan(MailboxSnapshot(7, 47, (47,)))
                work = await worker.load_classification_work(permanent, who)
                assert work is not None and await worker.record_classification_dispatch(
                    permanent, who, work
                )
                await worker.persist_classification_result(
                    permanent,
                    who,
                    work,
                    Result(reason=Reason.CONFIGURATION),
                    submitted=True,
                )
                tasks = await bot.list(who.actor)
                assert tasks[0].hold_reason == Reason.CONFIGURATION
                count = await worker.permit(permanent, who, True)
                assert count is not None and isinstance(count.payload, EmailNotice)
                assert count.payload.classification_text is None
                assert await worker.finish(
                    count,
                    DeliveryResult(ResultKind.DELIVERED, reference="fixture-message"),
                )
                after = await scan(MailboxSnapshot(7, 48, (48,)))
                assert await worker.load_classification_work(after, who) is None
                assert await worker.claim_classification_recovery(who) is None
                count = await worker.permit(after, who, True)
                assert count is not None and isinstance(count.payload, EmailNotice)
                assert count.payload.classification_text is None

        run(scenario())
