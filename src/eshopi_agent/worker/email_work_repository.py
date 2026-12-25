"""Durable per-message work protected by the owning monitor transaction."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from eshopi_agent.shared.rows import (
    EmailAccountRow,
    EmailClassificationRow,
    GrantRow,
    MailBatchRow,
    MailboxSyncRow,
    OccurrenceRow,
    RecoveryEpisodeRow,
    TaskRow,
)
from eshopi_agent.shared.tasks import CLASSIFY_AND_NOTIFY, State
from eshopi_agent.worker.email_classification import Category, Reason, Result, Work
from eshopi_agent.worker.execution import MAX_ATTEMPTS, RETRY_WINDOW, Claim, next_retry
from eshopi_agent.worker.run_state import hold, transition

SUMMARY_RETENTION = timedelta(days=30)
MAINTENANCE_PAGE = 100
BATCH_PAGE = 5


@dataclass(frozen=True)
class ClassificationClaim:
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


def has_due_item(now: datetime) -> ColumnElement[bool]:
    item = EmailClassificationRow
    return exists(
        select(item.uid).where(
            item.batch_id == MailBatchRow.id,
            or_(
                item.status == "submitting",
                and_(
                    item.status == "pending",
                    or_(item.ready_at.is_(None), item.ready_at <= now),
                ),
            ),
        )
    ).correlate(MailBatchRow)


async def deferred_batches(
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
        MailBatchRow.id == work.batch_id if work is not None else has_due_item(now)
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


async def work_rows(
    session: AsyncSession, batch: MailBatchRow
) -> list[EmailClassificationRow]:
    return list(
        (
            await session.scalars(
                select(EmailClassificationRow)
                .where(EmailClassificationRow.batch_id == batch.id)
                .order_by(EmailClassificationRow.uid)
                .with_for_update()
            )
        ).all()
    )


async def work_row(
    session: AsyncSession,
    scope: WorkScope,
    work: Work,
) -> EmailClassificationRow | None:
    if scope.batch.id != work.batch_id or scope.batch.uidvalidity != work.uidvalidity:
        return None
    return await session.get(
        EmailClassificationRow,
        (scope.task.id, scope.batch.account_id, work.uidvalidity, work.uid),
        with_for_update=True,
    )


def terminal(item: EmailClassificationRow, result: Result, now: datetime) -> None:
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


def expired(item: EmailClassificationRow, now: datetime) -> bool:
    return item.attempt_count >= MAX_ATTEMPTS or (
        item.first_attempt_at is not None
        and item.first_attempt_at + RETRY_WINDOW <= now
    )


def find_work(
    items: list[EmailClassificationRow], claim: Claim, now: datetime
) -> EmailClassificationRow | None:
    selected = None
    for item in items:
        if item.status == "submitting" and item.attempt_token != claim.token:
            # A prior claim may have sent the content. Recover without repeating it.
            item.model_id = item.model_duration_ms = None
            terminal(item, Result(reason=Reason.UNCERTAIN), now)
        if item.status != "pending":
            continue
        if expired(item, now):
            terminal(item, Result(reason=Reason.EXHAUSTED), now)
        elif selected is None and (item.ready_at is None or item.ready_at <= now):
            selected = item
    return selected


def begin(
    item: EmailClassificationRow, claim: Claim, now: datetime, prompt_id: int | None
) -> bool:
    if item.status != "pending" or (item.ready_at is not None and item.ready_at > now):
        return False
    if expired(item, now):
        terminal(item, Result(reason=Reason.EXHAUSTED), now)
        return False
    if prompt_id is None:
        terminal(item, Result(reason=Reason.CONFIGURATION), now)
        return False
    item.prompt_version_id = prompt_id
    item.attempt_count += 1
    item.first_attempt_at = item.first_attempt_at or now
    item.attempt_token = claim.token
    item.status = "submitting"
    return True


def finish(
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
        if expired(item, now) or (
            retry is not None and retry >= item.first_attempt_at + RETRY_WINDOW
        ):
            retry = None
        if retry is not None:
            item.attempt_token = None
            item.status = "pending"
            item.ready_at = retry
            return
        result = Result(reason=Reason.EXHAUSTED)
    terminal(item, result, now)


async def namespace_changed(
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
    hold(scope.task, scope.grant, scope.now, "email_namespace")
    if scope.occurrence.status == "claimed":
        transition(scope.occurrence, "review_required", scope.now, "email_namespace")


async def maintain(session: AsyncSession, now: datetime) -> None:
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
