"""Durable per-message work protected by the owning monitor transaction."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.shared.rows import (
    EmailClassificationRow,
    GrantRow,
    MailBatchRow,
    MailboxSyncRow,
    OccurrenceRow,
    TaskRow,
)
from eshopi_agent.worker.email_classification import Category, Reason, Result, Work
from eshopi_agent.worker.execution import MAX_ATTEMPTS, RETRY_WINDOW, Claim, next_retry
from eshopi_agent.worker.run_state import hold, transition

SUMMARY_RETENTION = timedelta(days=30)
MAINTENANCE_PAGE = 100


@dataclass(frozen=True)
class WorkScope:
    task: TaskRow
    grant: GrantRow
    occurrence: OccurrenceRow
    batch: MailBatchRow
    now: datetime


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
            terminal(item, Result(reason=Reason.UNCERTAIN), now)
        if item.status != "pending":
            continue
        if expired(item, now):
            terminal(item, Result(reason=Reason.EXHAUSTED), now)
        elif selected is None and (item.ready_at is None or item.ready_at <= now):
            selected = item
    return selected


def begin(item: EmailClassificationRow, claim: Claim, now: datetime) -> bool:
    if item.status != "pending" or (item.ready_at is not None and item.ready_at > now):
        return False
    if expired(item, now):
        terminal(item, Result(reason=Reason.EXHAUSTED), now)
        return False
    item.attempt_count += 1
    item.first_attempt_at = item.first_attempt_at or now
    item.attempt_token = claim.token
    item.status = "submitting"
    return True


def finish(
    item: EmailClassificationRow, result: Result, now: datetime, submitted: bool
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
    if result.reason == Reason.TEMPORARY:
        if not submitted:
            item.attempt_count += 1
            item.first_attempt_at = item.first_attempt_at or now
        assert item.first_attempt_at is not None
        retry = next_retry(item.first_attempt_at, now, item.attempt_count, timedelta())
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
    scope.batch.status = "canceled"
    scope.batch.pending_uids = None
    scope.batch.ready_at = None
    scope.batch.reason = "email_namespace"
    scope.batch.updated_at = scope.now
    hold(scope.task, scope.grant, scope.now, "email_namespace")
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
    canceled = (
        await session.scalars(
            select(EmailClassificationRow)
            .join(MailBatchRow, MailBatchRow.id == EmailClassificationRow.batch_id)
            .where(
                MailBatchRow.status == "canceled",
                EmailClassificationRow.status.in_(("pending", "submitting")),
            )
            .order_by(EmailClassificationRow.batch_id, EmailClassificationRow.uid)
            .limit(MAINTENANCE_PAGE)
            .with_for_update(of=EmailClassificationRow, skip_locked=True)
        )
    ).all()
    for item in canceled:
        item.reason = (
            Reason.UNCERTAIN if item.status == "submitting" else Reason.CANCELED
        )
        item.status = "canceled"
        item.ready_at = None
        item.attempt_token = None
        item.finished_at = now
