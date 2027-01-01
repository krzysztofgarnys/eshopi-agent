"""Classification persistence and recovery within the scheduled store transaction."""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from eshopi_agent.persistence.database import database_now
from eshopi_agent.persistence.email import monitoring, recovery
from eshopi_agent.persistence.email.account_models import (
    EmailAccountRow,
    LockedEmailAccount,
    lock_email_account,
)
from eshopi_agent.persistence.email.mailbox_models import EmailMessageSourceRow
from eshopi_agent.persistence.email.monitoring_models import (
    EmailClassificationRow,
    MailBatchRow,
    MailboxSyncRow,
    RecoveryEpisodeRow,
)
from eshopi_agent.persistence.prompts.versions import selected_prompt
from eshopi_agent.persistence.tasks.models import (
    GrantRow,
    OccurrenceRow,
    TaskRow,
)
from eshopi_agent.persistence.tasks.run_state import (
    hold_scheduled_task,
    update_occurrence_status,
)
from eshopi_agent.shared.classification import Category, Reason, Result
from eshopi_agent.shared.tasks import CLASSIFY_AND_NOTIFY, State
from eshopi_agent.worker.credential_crypto import CredentialCipher
from eshopi_agent.worker.email_classification import Work
from eshopi_agent.worker.execution import (
    MAX_ATTEMPTS,
    RETRY_WINDOW,
    Claim,
    WorkerIdentity,
    next_retry,
)

# Preserve the established scheduled-worker audit stream.
LOG = logging.getLogger("eshopi_agent.worker.repository")

SUMMARY_RETENTION = timedelta(days=30)
MAINTENANCE_PAGE = 100
BATCH_PAGE = 5


@dataclass(frozen=True)
class LockedClassificationScope:
    task: TaskRow
    grant: GrantRow
    occurrence: OccurrenceRow | None
    episode: RecoveryEpisodeRow | None
    now: datetime
    lease_until: datetime


@dataclass(frozen=True)
class WorkScope:
    task: TaskRow
    grant: GrantRow
    occurrence: OccurrenceRow
    batch: MailBatchRow
    now: datetime
    episode: RecoveryEpisodeRow | None = None


async def lock_recovery_task_and_grant(
    session: AsyncSession, task_id: UUID
) -> tuple[TaskRow | None, GrantRow | None]:
    task = await session.get(TaskRow, task_id, with_for_update=True)
    grant = await session.get(GrantRow, task_id, with_for_update=True)
    return task, grant


async def authorize_classification_work(
    session: AsyncSession,
    claim: Claim,
    identity: WorkerIdentity,
    task: TaskRow | None,
    grant: GrantRow | None,
    occurrence: OccurrenceRow | None,
    account: LockedEmailAccount | None,
    now: datetime,
    *,
    recovery_claim: bool,
    owns_occurrence: bool,
) -> LockedClassificationScope | None:
    if (
        task is None
        or grant is None
        or account is None
        or (
            grant.action != CLASSIFY_AND_NOTIFY
            or grant.actor_id != identity.actor
            or grant.bot_id != identity.bot
        )
    ):
        return None
    if not recovery_claim and (
        occurrence is None
        or not owns_occurrence
        or not monitoring.mailbox_access_is_authorized(
            task, grant, account, occurrence, identity
        )
    ):
        return None
    episode = await recovery.lock_recovery_episode_and_close_if_stale(
        session, task, grant, recovery.CLASSIFICATION, now
    )
    if recovery_claim:
        if (
            episode is None
            or episode.id != claim.occurrence_id
            or episode.claim_token != claim.token
            or episode.lease_until is None
            or episode.lease_until <= now
            or not recovery.matches(episode, task, grant, account)
        ):
            return None
        lease = episode.lease_until
    else:
        if episode is not None or await recovery.classification_recovery_is_stopped(
            session, task.id, grant.id
        ):
            return None
        assert occurrence is not None and occurrence.claim_until is not None
        lease = occurrence.claim_until
    return LockedClassificationScope(task, grant, occurrence, episode, now, lease)


async def load_classification_work(
    session: AsyncSession,
    scope: LockedClassificationScope,
    claim: Claim,
    cipher: CredentialCipher | None,
) -> Work | None:
    batches, sources = await _lock_classification_sources_and_batches(session, scope)
    for batch in batches:
        items = await _lock_batch_items(session, batch)
        item = select_pending_item(items, claim, scope.now)
        # Selection may settle expired retries or a previous uncertain intent.
        for outcome in items:
            _reconcile_source(sources[outcome.source_id], outcome)
        if item is None:
            continue
        occurrence = scope.occurrence or await session.get(
            OccurrenceRow, batch.originating_occurrence_id
        )
        if occurrence is None:
            continue
        endpoint, password = await monitoring.load_mailbox_connection(
            session,
            batch.account_id,
            occurrence,
            cipher,
        )
        return Work(
            batch.id,
            item.uidvalidity,
            item.uid,
            endpoint,
            password,
            (scope.lease_until - scope.now).total_seconds(),
        )
    return None


async def pin_prompt_and_record_dispatch(
    session: AsyncSession, scope: LockedClassificationScope, claim: Claim, work: Work
) -> str | None:
    pair = await _lock_classification_item(session, scope, work)
    if pair is None:
        return None
    item_scope, item, source = pair
    prompt = await selected_prompt(session, "classification", item.prompt_version_id)
    if (
        not mark_item_submitting(item, claim, scope.now, prompt.id if prompt else None)
        or prompt is None
    ):
        _reconcile_source(source, item)
        return None
    _audit(item_scope.occurrence, "classification_submit", "permitted")
    return prompt.instructions


async def persist_classification_result(
    session: AsyncSession,
    scope: LockedClassificationScope,
    claim: Claim,
    work: Work,
    result: Result,
    *,
    submitted: bool,
    namespace: int | None,
) -> None:
    pair = await _lock_classification_item(session, scope, work)
    if pair is None:
        return
    item_scope, item, source = pair
    if (item.status, item.attempt_token) != (
        ("submitting", claim.token) if submitted else ("pending", None)
    ):
        return
    if namespace is not None:
        await record_namespace_change(session, item_scope, namespace)
        if scope.episode is not None:
            recovery.close_recovery_episode(scope.episode, scope.now, "email_namespace")
        _audit(item_scope.occurrence, "classification_read", "email_namespace")
        return
    due = None
    episode = scope.episode
    if result.reason in {
        Reason.TEMPORARY,
        Reason.CONFIGURATION,
    }:
        if episode is None:
            episode = recovery.build_recovery_episode(
                scope.task,
                scope.grant,
                recovery.CLASSIFICATION,
                scope.now,
                result.reason,
            )
            session.add(episode)
        if result.reason == Reason.TEMPORARY:
            due = await recovery.record_recovery_failure(
                session, episode, scope.now, result.reason, result.retry_after
            )
        else:
            episode.last_failed_at = scope.now
            recovery.close_recovery_episode(episode, scope.now, result.reason)
    elif episode is not None and submitted and result.reason in {None, Reason.WITHHELD}:
        await recovery.record_recovery_success(session, episode, scope.now)
    apply_item_result(item, result, scope.now, submitted, recovery_due=due)
    _reconcile_source(source, item)
    _audit(item_scope.occurrence, "classification_result", item.reason or item.status)


async def claim_due_recovery_work(
    session: AsyncSession, identity: WorkerIdentity, lease_duration: timedelta
) -> Claim | None:
    episode_table = RecoveryEpisodeRow
    now = await database_now(session)
    candidate = (
        await session.execute(
            select(episode_table.id, episode_table.task_id)
            .where(
                episode_table.actor_id == identity.actor,
                episode_table.bot_id == identity.bot,
                episode_table.state == "active",
                episode_table.operation == recovery.CLASSIFICATION,
                episode_table.next_retry_at <= now,
                or_(
                    episode_table.lease_until.is_(None),
                    episode_table.lease_until <= now,
                ),
                recovery.active_recovery_scope(),
                exists(
                    select(MailBatchRow.id)
                    .join(
                        MailboxSyncRow,
                        MailboxSyncRow.task_id == MailBatchRow.task_id,
                    )
                    .where(
                        MailBatchRow.task_id == episode_table.task_id,
                        MailBatchRow.account_id == episode_table.account_id,
                        MailBatchRow.classification_grant_id == episode_table.grant_id,
                        MailBatchRow.uidvalidity == MailboxSyncRow.uidvalidity,
                        MailboxSyncRow.reset_uidvalidity.is_(None),
                        MailBatchRow.status == "delivered",
                        _has_due_work(now),
                    )
                    .correlate(episode_table)
                ),
            )
            .order_by(episode_table.next_retry_at, episode_table.id)
            .limit(1)
        )
    ).one_or_none()
    if candidate is None:
        return None
    episode_id, task_id = candidate
    task, grant = await lock_recovery_task_and_grant(session, task_id)
    account = (
        await lock_email_account(session, task.email_account_id)
        if task is not None and task.email_account_id is not None
        else None
    )
    episode = await session.get(episode_table, episode_id, with_for_update=True)
    now = await database_now(session)
    if (
        task is None
        or grant is None
        or account is None
        or episode is None
        or not recovery.matches(episode, task, grant, account)
        or episode.state != "active"
        or episode.next_retry_at is None
        or episode.next_retry_at > now
        or (episode.lease_until is not None and episode.lease_until > now)
    ):
        return None
    token = uuid4()
    episode.claim_token = token
    episode.lease_until = now + lease_duration
    episode.retry_count += 1
    return Claim(
        episode.id,
        task.id,
        recovery.CLASSIFICATION_CLAIM,
        identity.actor,
        token,
    )


async def release_recovery_claim(session: AsyncSession, claim: Claim) -> None:
    episode = await session.get(
        RecoveryEpisodeRow, claim.occurrence_id, with_for_update=True
    )
    if episode is not None and episode.claim_token == claim.token:
        episode.claim_token = None
        episode.lease_until = None


async def maintain_classification_work(session: AsyncSession) -> None:
    now = await database_now(session)
    await recovery.close_unauthorized_recovery_episodes(session, now)
    await expire_summaries_and_cancel_work(session, now)


def _has_due_work(now: datetime) -> ColumnElement[bool]:
    item = EmailClassificationRow
    return exists(
        select(item.uid).where(
            item.batch_id == MailBatchRow.id,
            item.canonical,
            or_(
                item.status == "submitting",
                and_(
                    item.status == "pending",
                    or_(item.ready_at.is_(None), item.ready_at <= now),
                ),
            ),
        )
    ).correlate(MailBatchRow)


async def _delivered_batches_with_work(
    session: AsyncSession,
    task: TaskRow,
    grant: GrantRow,
    now: datetime,
    work: Work | None,
) -> list[MailBatchRow]:
    sync = await session.get(MailboxSyncRow, task.id)
    if sync is None or sync.reset_uidvalidity is not None:
        return []
    query = select(MailBatchRow).where(
        MailBatchRow.task_id == task.id,
        MailBatchRow.account_id == task.email_account_id,
        MailBatchRow.classification_grant_id == grant.id,
        MailBatchRow.uidvalidity == sync.uidvalidity,
        MailBatchRow.status == "delivered",
        MailBatchRow.scan_through <= sync.scanned_through,
    )
    query = query.where(
        MailBatchRow.id == work.batch_id if work is not None else _has_due_work(now)
    )
    return list(
        (
            await session.scalars(
                query.order_by(MailBatchRow.scan_from, MailBatchRow.id).limit(
                    BATCH_PAGE
                )
            )
        ).all()
    )


async def _lock_batch_items(
    session: AsyncSession, batch: MailBatchRow
) -> list[EmailClassificationRow]:
    return list(
        (
            await session.scalars(
                select(EmailClassificationRow)
                .where(
                    EmailClassificationRow.batch_id == batch.id,
                    EmailClassificationRow.canonical,
                )
                .order_by(EmailClassificationRow.uid)
                .with_for_update()
            )
        ).all()
    )


async def _lock_work_item(
    session: AsyncSession,
    scope: WorkScope,
    work: Work,
) -> EmailClassificationRow | None:
    if scope.batch.id != work.batch_id or scope.batch.uidvalidity != work.uidvalidity:
        return None
    result = await session.scalars(
        select(EmailClassificationRow)
        .where(
            EmailClassificationRow.canonical,
            EmailClassificationRow.task_id == scope.task.id,
            EmailClassificationRow.account_id == scope.batch.account_id,
            EmailClassificationRow.uidvalidity == work.uidvalidity,
            EmailClassificationRow.uid == work.uid,
            EmailClassificationRow.batch_id == work.batch_id,
        )
        .with_for_update()
    )
    return result.one_or_none()


def _reconcile_source(
    source: EmailMessageSourceRow, item: EmailClassificationRow
) -> None:
    # Only the canonical result owns ordinary classification progress. A
    # historical hold can also represent missing grant or delivery evidence.
    if source.disposition not in ("discovered", "pending"):
        return
    if item.status in ("classified", "unclassified"):
        source.disposition = "held" if item.reason == Reason.UNCERTAIN else item.status


def settle_classification_item(
    item: EmailClassificationRow, result: Result, now: datetime
) -> None:
    item.status = (
        "unclassified" if result.category == Category.UNCLASSIFIED else "classified"
    )
    item.category = (
        None if result.category == Category.UNCLASSIFIED else result.category.value
    )
    item.summary = result.summary if result.category.eligible else None
    item.summary_expires_at = (
        now + SUMMARY_RETENTION if item.summary is not None else None
    )
    item.reason = result.reason
    item.ready_at = None
    item.attempt_token = None
    item.finished_at = now


def _retry_budget_exhausted(item: EmailClassificationRow, now: datetime) -> bool:
    return item.attempt_count >= MAX_ATTEMPTS or (
        item.first_attempt_at is not None
        and item.first_attempt_at + RETRY_WINDOW <= now
    )


def select_pending_item(
    items: list[EmailClassificationRow], claim: Claim, now: datetime
) -> EmailClassificationRow | None:
    selected = None
    for item in items:
        if item.status == "submitting" and item.attempt_token != claim.token:
            # A prior claim may have sent the content. Recover without repeating it.
            item.model_id = item.model_duration_ms = None
            settle_classification_item(item, Result(reason=Reason.UNCERTAIN), now)
        if item.status != "pending":
            continue
        if _retry_budget_exhausted(item, now):
            settle_classification_item(item, Result(reason=Reason.EXHAUSTED), now)
        elif selected is None and (item.ready_at is None or item.ready_at <= now):
            selected = item
    return selected


def mark_item_submitting(
    item: EmailClassificationRow, claim: Claim, now: datetime, prompt_id: int | None
) -> bool:
    if item.status != "pending" or (item.ready_at is not None and item.ready_at > now):
        return False
    if _retry_budget_exhausted(item, now):
        settle_classification_item(item, Result(reason=Reason.EXHAUSTED), now)
        return False
    if prompt_id is None:
        settle_classification_item(item, Result(reason=Reason.CONFIGURATION), now)
        return False
    item.prompt_version_id = prompt_id
    item.attempt_count += 1
    item.first_attempt_at = item.first_attempt_at or now
    item.attempt_token = claim.token
    item.status = "submitting"
    return True


def apply_item_result(
    item: EmailClassificationRow,
    result: Result,
    now: datetime,
    submitted: bool,
    *,
    recovery_due: datetime | None = None,
) -> None:
    if result.reason == Reason.DEFERRED and submitted:
        # A local deadline consumed the remaining budget before the request began.
        item.status = "pending"
        item.attempt_token = None
        item.attempt_count -= 1
        if item.attempt_count == 0:
            item.first_attempt_at = None
        item.ready_at = None
        return
    observation = result.observation
    item.model_id = observation.model_id if observation else None
    item.model_duration_ms = observation.duration_ms if observation else None
    if result.reason == Reason.TEMPORARY:
        if not submitted:
            item.attempt_count += 1
            item.first_attempt_at = item.first_attempt_at or now
        assert item.first_attempt_at is not None
        retry = recovery_due or next_retry(
            item.first_attempt_at, now, item.attempt_count, timedelta()
        )
        if _retry_budget_exhausted(item, now) or (
            retry is not None and retry >= item.first_attempt_at + RETRY_WINDOW
        ):
            retry = None
        if retry is not None:
            item.attempt_token = None
            item.status = "pending"
            item.ready_at = retry
            return
        result = Result(reason=Reason.EXHAUSTED)
    settle_classification_item(item, result, now)


async def record_namespace_change(
    session: AsyncSession, scope: WorkScope, namespace: int
) -> None:
    sync = await session.get(MailboxSyncRow, scope.task.id, with_for_update=True)
    if sync is not None:
        sync.observed_uidvalidity = namespace
        sync.reset_uidvalidity = None
        sync.revision += 1
        sync.updated_at = scope.now
    if scope.batch.status == "pending":
        scope.batch.status = "canceled"
        scope.batch.pending_uids = None
        scope.batch.ready_at = None
        scope.batch.reason = "email_namespace"
        scope.batch.updated_at = scope.now
    hold_scheduled_task(scope.task, scope.grant, scope.now, "email_namespace")
    if scope.occurrence.status == "claimed":
        update_occurrence_status(
            scope.occurrence, "review_required", scope.now, "email_namespace"
        )


async def expire_summaries_and_cancel_work(
    session: AsyncSession, now: datetime
) -> None:
    expired_summaries = (
        await session.scalars(
            select(EmailClassificationRow)
            .where(EmailClassificationRow.summary_expires_at <= now)
            .order_by(EmailClassificationRow.summary_expires_at)
            .limit(MAINTENANCE_PAGE)
            .with_for_update(skip_locked=True)
        )
    ).all()
    for item in expired_summaries:
        item.summary = None
        item.summary_expires_at = None
        item.reason = Reason.EXPIRED
    authorized = exists(
        select(TaskRow.id)
        .join(GrantRow, GrantRow.task_id == TaskRow.id)
        .join(EmailAccountRow, EmailAccountRow.id == TaskRow.email_account_id)
        .join(MailboxSyncRow, MailboxSyncRow.task_id == TaskRow.id)
        .where(
            TaskRow.id == MailBatchRow.task_id,
            TaskRow.state == State.ENABLED,
            GrantRow.id == MailBatchRow.classification_grant_id,
            GrantRow.action == CLASSIFY_AND_NOTIFY,
            GrantRow.held_at.is_(None),
            EmailAccountRow.id == MailBatchRow.account_id,
            EmailAccountRow.enabled.is_(True),
            EmailAccountRow.authorization_generation == GrantRow.account_generation,
            MailboxSyncRow.uidvalidity == MailBatchRow.uidvalidity,
            MailboxSyncRow.reset_uidvalidity.is_(None),
        )
        .correlate(MailBatchRow)
    )
    canceled = (
        await session.scalars(
            select(EmailClassificationRow)
            .join(MailBatchRow, MailBatchRow.id == EmailClassificationRow.batch_id)
            .where(
                or_(
                    MailBatchRow.status == "canceled",
                    and_(MailBatchRow.status == "delivered", ~authorized),
                ),
                EmailClassificationRow.status.in_(("pending", "submitting")),
            )
            .order_by(EmailClassificationRow.batch_id, EmailClassificationRow.uid)
            .limit(MAINTENANCE_PAGE)
            .with_for_update(of=EmailClassificationRow, skip_locked=True)
        )
    ).all()
    for item in canceled:
        if item.status == "submitting":
            item.model_id = item.model_duration_ms = None
        item.reason = (
            Reason.UNCERTAIN if item.status == "submitting" else Reason.CANCELED
        )
        item.status = "canceled"
        item.ready_at = None
        item.attempt_token = None
        item.finished_at = now


def _audit(occurrence: OccurrenceRow, action: str, result: str) -> None:
    LOG.info(
        "actor=%s task=%s occurrence=%s operation=%s result=%s",
        occurrence.actor_id,
        occurrence.task_id,
        occurrence.id,
        action,
        result,
    )


async def _lock_classification_sources_and_batches(
    session: AsyncSession, scope: LockedClassificationScope, work: Work | None = None
) -> tuple[list[MailBatchRow], dict[UUID, EmailMessageSourceRow]]:
    # The caller holds task, grant and account. Discover the bounded page
    # first so all source locks precede notification batch and result locks.
    task, grant = scope.task, scope.grant
    pending_id = None
    if scope.occurrence is not None:
        pending_id = await session.scalar(
            select(MailBatchRow.id).where(
                MailBatchRow.task_id == task.id,
                MailBatchRow.status == "pending",
                MailBatchRow.classification_grant_id == grant.id,
                MailBatchRow.account_id == task.email_account_id,
            )
        )
        if work is not None and pending_id != work.batch_id:
            pending_id = None
    batches = (
        []
        if pending_id is not None and work is not None
        else await _delivered_batches_with_work(session, task, grant, scope.now, work)
    )
    batch_ids = [batch.id for batch in batches]
    if pending_id is not None:
        batch_ids.append(pending_id)
    if not batch_ids:
        return [], {}
    source = EmailMessageSourceRow
    result = EmailClassificationRow
    locked = await session.scalars(
        select(source)
        .where(
            source.account_id == task.email_account_id,
            source.id.in_(
                select(result.source_id).where(
                    result.batch_id.in_(batch_ids), result.canonical
                )
            ),
        )
        .order_by(source.id)
        .with_for_update()
    )
    sources = {message.id: message for message in locked}
    if pending_id is not None:
        pending = await monitoring.lock_pending_notification_batch(session, task.id)
        if (
            pending is not None
            and pending.id == pending_id
            and pending.status == "pending"
            and pending.classification_grant_id == grant.id
            and pending.account_id == task.email_account_id
        ):
            batches.insert(0, pending)
    return batches, sources


async def _lock_classification_item(
    session: AsyncSession, scope: LockedClassificationScope, work: Work
) -> tuple[WorkScope, EmailClassificationRow, EmailMessageSourceRow] | None:
    batches, sources = await _lock_classification_sources_and_batches(
        session, scope, work
    )
    for batch in batches:
        occurrence = scope.occurrence or await session.get(
            OccurrenceRow, batch.originating_occurrence_id
        )
        if occurrence is None:
            continue
        item_scope = WorkScope(
            scope.task, scope.grant, occurrence, batch, scope.now, scope.episode
        )
        item = await _lock_work_item(session, item_scope, work)
        if item is not None:
            return item_scope, item, sources[item.source_id]
    return None
