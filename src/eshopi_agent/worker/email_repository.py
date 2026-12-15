"""Transactional IMAP progress and notification batches for an existing occurrence."""

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.shared.rows import (
    AttemptRow,
    EmailAccountRow,
    GrantRow,
    LockedEmailAccount,
    MailBatchRow,
    MailboxSyncRow,
    OccurrenceRow,
    TaskRow,
)
from eshopi_agent.shared.scheduling import InvalidSchedule, due_slots
from eshopi_agent.shared.tasks import (
    EMAIL_MONITOR,
    READ_AND_NOTIFY,
    ReminderScope,
    State,
)
from eshopi_agent.worker.credential_crypto import (
    Binding,
    CredentialCipher,
    CredentialError,
)
from eshopi_agent.worker.credential_store import read_password
from eshopi_agent.worker.email_accounts import INTEGRATION
from eshopi_agent.worker.email_imap import (
    UID_MAX,
    WINDOW,
    Endpoint,
    FailureKind,
    MailboxSnapshot,
    ReadCursor,
)
from eshopi_agent.worker.execution import (
    MAX_ATTEMPTS,
    OWNERSHIP_SECONDS,
    RETRY_WINDOW,
    Claim,
    DeliveryResult,
    Dispatch,
    Reason,
    ResultKind,
    WorkerIdentity,
    next_retry,
)
from eshopi_agent.worker.run_state import hold, transition

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class ReadPermit:
    endpoint: Endpoint = field(repr=False)
    cursor: ReadCursor
    revision: int
    budget: float
    password: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class EmailNotice:
    alias: str
    count: int


async def pending_batch(session: AsyncSession, task: UUID) -> MailBatchRow | None:
    batch: MailBatchRow | None = await session.scalar(
        select(MailBatchRow)
        .where(
            MailBatchRow.task_id == task,
            MailBatchRow.status.in_(("pending", "dispatching")),
        )
        .with_for_update()
    )
    return batch


def authorized(
    task: TaskRow | None,
    grant: GrantRow | None,
    account: LockedEmailAccount | None,
    row: OccurrenceRow,
    identity: WorkerIdentity,
) -> bool:
    return bool(
        task is not None
        and grant is not None
        and account is not None
        and task.id == row.task_id
        and task.task_type == row.task_type == EMAIL_MONITOR
        and task.owner_id == grant.actor_id == row.actor_id == identity.actor
        and task.state == State.ENABLED
        and grant.id == row.grant_id
        and grant.held_at is None
        and grant.bot_id == identity.bot
        and grant.chat_id > 0
        and grant.action == READ_AND_NOTIFY
        and grant.email_account_id == task.email_account_id == account.id
        and account.enabled
        and grant.account_generation == account.authorization_generation
    )


async def prepare_read(
    session: AsyncSession,
    task: TaskRow,
    account: LockedEmailAccount,
    grant: GrantRow,
    row: OccurrenceRow,
    now: datetime,
    cipher: CredentialCipher | None,
) -> ReadPermit | None:
    sync = await session.get(MailboxSyncRow, task.id, with_for_update=True)
    if await pending_batch(session, task.id) is not None:
        return None
    try:
        due = due_slots(task.schedule(), row.due_at, now).due
    except InvalidSchedule:
        hold(task, grant, now, Reason.SCHEDULE_INVALID)
        transition(row, "failed", now, Reason.SCHEDULE_INVALID)
        return None
    if due != row.due_at:
        transition(row, "missed", now, Reason.SUPERSEDED)
        return None
    host, port, username = (
        await session.execute(
            select(
                EmailAccountRow.host, EmailAccountRow.port, EmailAccountRow.login
            ).where(EmailAccountRow.id == account.id)
        )
    ).one()
    endpoint = Endpoint(host, port, username)
    password = None
    if cipher is not None:
        try:
            password = await read_password(
                session,
                cipher,
                Binding(INTEGRATION, account.id, host, port),
            )
        except CredentialError as error:
            LOG.warning(
                "actor=%s task=%s occurrence=%s operation=credential_read result=%s",
                row.actor_id,
                row.task_id,
                row.id,
                error,
            )
    assert row.claim_until is not None
    budget = (row.claim_until - now).total_seconds()
    if sync is None:
        return ReadPermit(endpoint, ReadCursor(), 0, budget, password)
    return ReadPermit(
        endpoint,
        ReadCursor(sync.uidvalidity, sync.scanned_through, sync.reset_uidvalidity),
        sync.revision,
        budget,
        password,
    )


async def record_read(
    session: AsyncSession,
    task: TaskRow,
    grant: GrantRow,
    row: OccurrenceRow,
    permit: ReadPermit,
    result: MailboxSnapshot | FailureKind,
    now: datetime,
) -> None:
    sync = await session.get(MailboxSyncRow, task.id, with_for_update=True)
    if permit.revision != (sync.revision if sync is not None else 0):
        return
    if isinstance(result, FailureKind):
        if result != FailureKind.TEMPORARY:
            hold(task, grant, now, result)
        transition(row, "failed", now, result)
    else:
        await _record_snapshot(session, task, grant, row, sync, result, now)
    LOG.info(
        "actor=%s task=%s occurrence=%s operation=email_read result=%s",
        row.actor_id,
        row.task_id,
        row.id,
        row.reason or "batch_prepared",
    )


async def _record_snapshot(
    session: AsyncSession,
    task: TaskRow,
    grant: GrantRow,
    row: OccurrenceRow,
    sync: MailboxSyncRow | None,
    result: MailboxSnapshot,
    now: datetime,
) -> None:
    assert task.email_account_id is not None
    reset = sync is not None and sync.reset_uidvalidity == result.uidvalidity
    if (
        not 1 <= result.uidvalidity <= UID_MAX
        or not 0 <= result.scanned_through <= UID_MAX
    ):
        hold(task, grant, now, FailureKind.PROTOCOL)
        transition(row, "failed", now, FailureKind.PROTOCOL)
        return
    if (
        sync is not None
        and not reset
        and (
            sync.uidvalidity != result.uidvalidity
            or sync.reset_uidvalidity is not None
            or result.scanned_through < sync.scanned_through
        )
    ):
        sync.observed_uidvalidity = result.uidvalidity
        sync.reset_uidvalidity = None
        sync.revision += 1
        sync.updated_at = now
        hold(task, grant, now, "email_namespace")
        transition(row, "review_required", now, "email_namespace")
        return
    baseline = sync is None or reset
    low = sync.scanned_through + 1 if sync is not None and not baseline else 1
    if (
        (baseline and result.uids)
        or (not baseline and result.scanned_through - low >= WINDOW)
        or any(not low <= uid <= result.scanned_through for uid in result.uids)
        or tuple(sorted(set(result.uids))) != result.uids
    ):
        hold(task, grant, now, FailureKind.PROTOCOL)
        transition(row, "failed", now, FailureKind.PROTOCOL)
        return
    if sync is None:
        sync = MailboxSyncRow(
            task_id=task.id,
            account_id=task.email_account_id,
            mailbox="INBOX",
            revision=0,
        )
        session.add(sync)
    sync.uidvalidity = result.uidvalidity
    sync.scanned_through = result.scanned_through
    sync.revision += 1
    sync.updated_at = now
    sync.observed_uidvalidity = None
    sync.reset_uidvalidity = None
    if not result.uids:
        transition(
            row, "completed", now, "email_baseline" if baseline else "email_empty"
        )
        return
    session.add(
        MailBatchRow(
            id=uuid4(),
            task_id=task.id,
            account_id=task.email_account_id,
            originating_occurrence_id=row.id,
            uidvalidity=result.uidvalidity,
            scan_from=low,
            scan_through=result.scanned_through,
            message_count=len(result.uids),
            pending_uids=list(result.uids),
            status="pending",
            attempt_count=0,
            updated_at=now,
        )
    )


async def permit_send(
    session: AsyncSession,
    task: TaskRow,
    grant: GrantRow,
    account: LockedEmailAccount,
    row: OccurrenceRow,
    claim: Claim,
    now: datetime,
) -> Dispatch | None:
    batch = await pending_batch(session, task.id)
    if batch is None or batch.status != "pending" or batch.account_id != account.id:
        return None
    budget = float(OWNERSHIP_SECONDS)
    if batch.first_dispatch_at is None:
        try:
            due = due_slots(task.schedule(), row.due_at, now).due
        except InvalidSchedule:
            hold(task, grant, now, Reason.SCHEDULE_INVALID)
            transition(row, "failed", now, Reason.SCHEDULE_INVALID)
            return None
        if due != row.due_at:
            transition(row, "missed", now, Reason.SUPERSEDED)
            return None
    else:
        budget = min(
            budget, (batch.first_dispatch_at + RETRY_WINDOW - now).total_seconds()
        )
    if budget <= 0 or batch.attempt_count >= MAX_ATTEMPTS:
        hold(task, grant, now, Reason.RETRY_EXHAUSTED)
        settle_batch(batch, "failed", now, Reason.RETRY_EXHAUSTED)
        transition(row, "failed", now, Reason.RETRY_EXHAUSTED)
        return None
    if batch.ready_at is not None and batch.ready_at > now:
        transition(row, "retry_wait", now, ready_at=batch.ready_at)
        return None
    number = 1 + (
        await session.scalar(
            select(func.max(AttemptRow.number)).where(
                AttemptRow.occurrence_id == row.id
            )
        )
        or 0
    )
    row.status = "dispatching"
    row.claim_until = now + timedelta(seconds=budget)
    row.updated_at = now
    batch.status = "dispatching"
    batch.ready_at = None
    batch.updated_at = now
    batch.first_dispatch_at = batch.first_dispatch_at or now
    batch.attempt_count += 1
    session.add(
        AttemptRow(
            occurrence_id=row.id,
            number=number,
            dispatch_token=claim.token,
            started_at=now,
            status="dispatching",
            batch_id=batch.id,
        )
    )
    return Dispatch(
        claim,
        ReminderScope(grant.actor_id, grant.bot_id, grant.chat_id),
        EmailNotice(account.alias, batch.message_count),
        number,
        budget,
        batch.id,
    )


def settle_batch(
    batch: MailBatchRow, status: str, now: datetime, reason: str | None = None
) -> None:
    batch.status = status
    batch.updated_at = now
    batch.ready_at = None
    batch.pending_uids = None
    batch.reason = reason


def record_send(
    task: TaskRow | None,
    grant: GrantRow | None,
    account: LockedEmailAccount | None,
    row: OccurrenceRow,
    batch: MailBatchRow,
    attempt: AttemptRow,
    result: DeliveryResult,
    now: datetime,
) -> None:
    kind, reason = result.kind, result.reason or Reason.REJECTED
    attempt.finished_at = max(now, attempt.started_at)
    if kind == ResultKind.DELIVERED:
        reference = result.reference
        if reference is not None and re.fullmatch(r"[A-Za-z0-9._:-]{1,64}", reference):
            attempt.status = kind
            attempt.provider_reference = reference
            settle_batch(batch, "delivered", now)
            transition(row, "delivered", now)
            return
        kind, reason = ResultKind.UNCERTAIN, Reason.DELIVERY_UNKNOWN
    attempt.status = kind
    attempt.reason = reason
    active = grant is not None and authorized(
        task, grant, account, row, WorkerIdentity(row.actor_id, grant.bot_id)
    )
    if kind == ResultKind.UNCERTAIN:
        if active:
            hold(task, grant, now, reason)
        settle_batch(batch, "uncertain", now, reason)
        transition(row, "review_required", now, reason)
        return
    if kind == ResultKind.TEMPORARY:
        assert batch.first_dispatch_at is not None
        retry = next_retry(
            batch.first_dispatch_at, now, batch.attempt_count, result.retry_after
        )
        if retry is not None and task is not None:
            batch.status = "pending"
            batch.ready_at = retry
            batch.updated_at = now
            if active:
                transition(row, "retry_wait", now, ready_at=retry)
            else:
                transition(row, "canceled", now, Reason.GRANT_REVOKED)
            return
        reason = Reason.RETRY_EXHAUSTED if task is not None else Reason.GRANT_REVOKED
    if active:
        hold(task, grant, now, reason)
    settle_batch(batch, "failed", now, reason)
    transition(row, "failed", now, reason)
