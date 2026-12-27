"""Transactional IMAP progress and notification batches for an existing occurrence."""

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.shared.rows import (
    AttemptRow,
    EmailAccountRow,
    EmailClassificationRow,
    GrantRow,
    LockedEmailAccount,
    MailBatchRow,
    MailboxSyncRow,
    OccurrenceRow,
    RecoveryEpisodeRow,
    TaskRow,
)
from eshopi_agent.shared.scheduling import InvalidSchedule, due_slots
from eshopi_agent.shared.tasks import (
    CLASSIFY_AND_NOTIFY,
    EMAIL_MONITOR,
    READ_AND_NOTIFY,
    ReminderScope,
    State,
)
from eshopi_agent.worker import email_recovery_repository as recovery
from eshopi_agent.worker.credential_crypto import (
    Binding,
    CredentialCipher,
    CredentialError,
)
from eshopi_agent.worker.credential_store import read_password
from eshopi_agent.worker.email_accounts import INTEGRATION
from eshopi_agent.worker.email_classification import BATCH_SIZE, Category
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
    classification_text: str | None = field(default=None, repr=False)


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
        and grant.action in (READ_AND_NOTIFY, CLASSIFY_AND_NOTIFY)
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
    episode = await recovery.active(session, task, grant, recovery.IMAP, now)
    if await pending_batch(session, task.id) is not None:
        return None
    try:
        due = due_slots(task.schedule(), row.due_at, now).due
    except InvalidSchedule:
        hold(task, grant, now, Reason.SCHEDULE_INVALID)
        transition(row, "failed", now, Reason.SCHEDULE_INVALID)
        return None
    if episode is not None and episode.occurrence_id == row.id:
        assert episode.next_retry_at is not None
        if episode.next_retry_at > now:
            transition(
                row,
                "retry_wait",
                now,
                ready_at=episode.next_retry_at,
            )
            return None
        episode.retry_count += 1
    elif due != row.due_at:
        transition(row, "missed", now, Reason.SUPERSEDED)
        return None
    sync = await session.get(MailboxSyncRow, task.id, with_for_update=True)
    endpoint, password = await content_connection(session, account.id, row, cipher)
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


async def content_connection(
    session: AsyncSession,
    row_account: UUID,
    row: OccurrenceRow,
    cipher: CredentialCipher | None,
) -> tuple[Endpoint, str | None]:
    host, port, username = (
        await session.execute(
            select(
                EmailAccountRow.host, EmailAccountRow.port, EmailAccountRow.login
            ).where(EmailAccountRow.id == row_account)
        )
    ).one()
    endpoint = Endpoint(host, port, username)
    password = None
    if cipher is not None:
        try:
            password = await read_password(
                session,
                cipher,
                Binding(INTEGRATION, row_account, host, port),
            )
        except CredentialError as error:
            LOG.warning(
                "actor=%s task=%s occurrence=%s operation=credential_read result=%s",
                row.actor_id,
                row.task_id,
                row.id,
                error,
            )
    return endpoint, password


async def record_read(
    session: AsyncSession,
    task: TaskRow,
    grant: GrantRow,
    row: OccurrenceRow,
    permit: ReadPermit,
    result: MailboxSnapshot | FailureKind,
    now: datetime,
) -> None:
    episode = await recovery.active(session, task, grant, recovery.IMAP, now)
    sync = await session.get(MailboxSyncRow, task.id, with_for_update=True)
    if permit.revision != (sync.revision if sync is not None else 0):
        return
    if result == FailureKind.TEMPORARY:
        if episode is None:
            episode = recovery.make_episode(
                task, grant, recovery.IMAP, now, result, row.id
            )
            session.add(episode)
        due = await recovery.failed(session, episode, now, result)
        transition(row, "retry_wait", now, ready_at=due)
    elif isinstance(result, FailureKind):
        if episode is not None:
            episode.last_failed_at = now
            recovery.close(episode, now, result)
        hold(task, grant, now, result)
        transition(row, "failed", now, result)
    else:
        await _record_snapshot(session, task, grant, row, sync, result, now)
        if episode is not None and episode.occurrence_id == row.id:
            if row.status in {"failed", "review_required"}:
                episode.last_failed_at = now
                recovery.close(episode, now, row.reason or "email_protocol")
            else:
                task.next_due_at = due_slots(task.schedule(), row.due_at, now).next_due
                await recovery.recovered(session, episode, now)
    LOG.info(
        "actor=%s task=%s occurrence=%s operation=email_read result=%s",
        row.actor_id,
        row.task_id,
        row.id,
        result if isinstance(result, FailureKind) else row.reason or "batch_prepared",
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
    authorized_classification = grant.action == CLASSIFY_AND_NOTIFY
    classify = authorized_classification and not await recovery.classification_stopped(
        session, task.id, grant.id
    )
    selected = result.uids[:BATCH_SIZE] if classify else result.uids
    scanned_through = (
        selected[-1] if len(selected) < len(result.uids) else result.scanned_through
    )
    sync.scanned_through = scanned_through
    sync.revision += 1
    sync.updated_at = now
    sync.observed_uidvalidity = None
    sync.reset_uidvalidity = None
    if not result.uids:
        transition(
            row, "completed", now, "email_baseline" if baseline else "email_empty"
        )
        return
    batch_id = uuid4()
    # ## dodanie rekordu mail_notification_batches
    session.add(
        MailBatchRow(
            id=batch_id,
            classification_grant_id=grant.id if authorized_classification else None,
            task_id=task.id,
            account_id=task.email_account_id,
            originating_occurrence_id=row.id,
            uidvalidity=result.uidvalidity,
            scan_from=low,
            scan_through=scanned_through,
            message_count=len(selected),
            pending_uids=list(selected),
            status="pending",
            attempt_count=0,
            updated_at=now,
        )
    )

    if classify:
        await session.flush()
        # ## dodanie rekordu email_classifications
        session.add_all(
            EmailClassificationRow(
                task_id=task.id,
                account_id=task.email_account_id,
                batch_id=batch_id,
                uidvalidity=result.uidvalidity,
                uid=uid,
                status="pending",
                attempt_count=0,
            )
            for uid in selected
        )


async def _classification_notice(
    session: AsyncSession,
    batch: MailBatchRow,
    row: OccurrenceRow,
    alias: str,
    now: datetime,
) -> EmailNotice | None:
    outcomes = (
        await session.scalars(
            select(EmailClassificationRow)
            .where(EmailClassificationRow.batch_id == batch.id)
            .order_by(EmailClassificationRow.uid)
        )
    ).all()
    if len(outcomes) != batch.message_count:
        settle_batch(batch, "failed", now, "classification_state_invalid")
        transition(row, "failed", now, "classification_state_invalid")
        return None
    unsettled = [item for item in outcomes if item.status in {"pending", "submitting"}]
    if unsettled:
        ready = min(item.ready_at or now for item in unsettled)
        transition(
            row, "retry_wait", now, ready_at=max(ready, now + timedelta(seconds=2))
        )
        return None
    labels = {
        Category.IMPORTANT: "Important",
        Category.RESPONSE: "Requires response",
        Category.INFORMATIONAL: "Informational",
        Category.SPAM: "Spam",
        Category.UNCLASSIFIED: "Unclassified",
    }
    counts = dict.fromkeys(labels, 0)
    summaries = []
    withheld = 0
    for item in outcomes:
        category = (
            Category(item.category)
            if item.category is not None
            else Category.UNCLASSIFIED
        )
        counts[category] += 1
        if category.eligible:
            if (
                item.summary is not None
                and item.summary_expires_at is not None
                and item.summary_expires_at > now
            ):
                summaries.append(f"{labels[category]} (AI summary): {item.summary}")
            else:
                withheld += 1
    text = "\n".join(
        [
            f"{alias}: email classification",
            " | ".join(
                f"{label} {counts[category]}" for category, label in labels.items()
            ),
            *summaries,
            *([f"Summaries unavailable: {withheld}"] if withheld else []),
        ]
    )
    return EmailNotice(alias, batch.message_count, text)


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
    notice = EmailNotice(account.alias, batch.message_count)
    if batch.classification_grant_id is not None:
        if (
            grant.action != CLASSIFY_AND_NOTIFY
            or batch.classification_grant_id != grant.id
        ):
            settle_batch(batch, "canceled", now, Reason.GRANT_REVOKED)
            transition(row, "canceled", now, Reason.GRANT_REVOKED)
            return None
        if await recovery.active(
            session, task, grant, recovery.CLASSIFICATION, now
        ) is None and not await recovery.classification_stopped(
            session, task.id, grant.id
        ):
            classified = await _classification_notice(
                session, batch, row, account.alias, now
            )
            if classified is None:
                return None
            notice = classified
    elif grant.action == CLASSIFY_AND_NOTIFY:
        transition(row, "canceled", now, Reason.GRANT_REVOKED)
        return None
    budget = float(OWNERSHIP_SECONDS)
    if batch.first_dispatch_at is None:
        try:
            due = due_slots(task.schedule(), row.due_at, now).due
        except InvalidSchedule:
            hold(task, grant, now, Reason.SCHEDULE_INVALID)
            transition(row, "failed", now, Reason.SCHEDULE_INVALID)
            return None
        if (
            due != row.due_at
            and batch.classification_grant_id is None
            and not (
                batch.originating_occurrence_id == row.id
                and await session.scalar(
                    select(
                        exists().where(
                            RecoveryEpisodeRow.occurrence_id == row.id,
                            RecoveryEpisodeRow.grant_id == grant.id,
                            RecoveryEpisodeRow.state == "recovered",
                        )
                    )
                )
            )
        ):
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
        notice,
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
