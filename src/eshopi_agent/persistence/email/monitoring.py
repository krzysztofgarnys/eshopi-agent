"""Mailbox synchronization and notification writes in the scheduled transaction."""

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.integrations.imap import (
    UID_MAX,
    WINDOW,
    Endpoint,
    FailureKind,
    MailboxSnapshot,
    ReadCursor,
)
from eshopi_agent.persistence.email import recovery
from eshopi_agent.persistence.email.account_models import (
    EmailAccountRow,
    LockedEmailAccount,
)
from eshopi_agent.persistence.email.credentials import read_bound_password
from eshopi_agent.persistence.email.mailbox_models import EmailMessageSourceRow
from eshopi_agent.persistence.email.monitoring_models import (
    EmailClassificationRow,
    MailBatchRow,
    MailboxSyncRow,
    RecoveryEpisodeRow,
)
from eshopi_agent.persistence.tasks.attempt_models import AttemptRow
from eshopi_agent.persistence.tasks.models import (
    GrantRow,
    OccurrenceRow,
    TaskRow,
)
from eshopi_agent.persistence.tasks.run_state import (
    hold_scheduled_task,
    update_occurrence_status,
)
from eshopi_agent.shared.classification import Category
from eshopi_agent.shared.email_accounts import IMAP_INTEGRATION
from eshopi_agent.shared.scheduling import InvalidSchedule, due_slots
from eshopi_agent.shared.tasks import (
    CLASSIFY_AND_NOTIFY,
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
from eshopi_agent.worker.email_classification import BATCH_SIZE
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

# Keep the existing Worker log channel for mailbox audit events.
LOG = logging.getLogger("eshopi_agent.worker.email_repository")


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


async def lock_pending_notification_batch(
    session: AsyncSession, task_id: UUID
) -> MailBatchRow | None:
    batch: MailBatchRow | None = await session.scalar(
        select(MailBatchRow)
        .where(
            MailBatchRow.task_id == task_id,
            MailBatchRow.status.in_(("pending", "dispatching")),
        )
        .with_for_update()
    )
    return batch


def mailbox_access_is_authorized(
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


async def prepare_mailbox_access(
    session: AsyncSession,
    task: TaskRow,
    account: LockedEmailAccount,
    grant: GrantRow,
    row: OccurrenceRow,
    now: datetime,
    cipher: CredentialCipher | None,
) -> ReadPermit | None:
    episode = await recovery.lock_recovery_episode_and_close_if_stale(
        session, task, grant, recovery.IMAP, now
    )
    if await lock_pending_notification_batch(session, task.id) is not None:
        return None
    try:
        due = due_slots(task.schedule(), row.due_at, now).due
    except InvalidSchedule:
        hold_scheduled_task(task, grant, now, Reason.SCHEDULE_INVALID)
        update_occurrence_status(row, "failed", now, Reason.SCHEDULE_INVALID)
        return None
    if episode is not None and episode.occurrence_id == row.id:
        assert episode.next_retry_at is not None
        if episode.next_retry_at > now:
            update_occurrence_status(
                row,
                "retry_wait",
                now,
                ready_at=episode.next_retry_at,
            )
            return None
        episode.retry_count += 1
    elif due != row.due_at:
        update_occurrence_status(row, "missed", now, Reason.SUPERSEDED)
        return None
    sync = await session.get(MailboxSyncRow, task.id, with_for_update=True)
    endpoint, password = await load_mailbox_connection(session, account.id, row, cipher)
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


async def load_mailbox_connection(
    session: AsyncSession,
    account_id: UUID,
    row: OccurrenceRow,
    cipher: CredentialCipher | None,
) -> tuple[Endpoint, str | None]:
    host, port, username = (
        await session.execute(
            select(
                EmailAccountRow.host, EmailAccountRow.port, EmailAccountRow.login
            ).where(EmailAccountRow.id == account_id)
        )
    ).one()
    endpoint = Endpoint(host, port, username)
    password = None
    if cipher is not None:
        try:
            password = await read_bound_password(
                session,
                cipher,
                Binding(IMAP_INTEGRATION, account_id, host, port),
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


async def persist_mailbox_read(
    session: AsyncSession,
    task: TaskRow,
    grant: GrantRow,
    row: OccurrenceRow,
    permit: ReadPermit,
    snapshot_or_failure: MailboxSnapshot | FailureKind,
    now: datetime,
) -> None:
    episode = await recovery.lock_recovery_episode_and_close_if_stale(
        session, task, grant, recovery.IMAP, now
    )
    mailbox_sync = await session.get(MailboxSyncRow, task.id, with_for_update=True)
    if permit.revision != (mailbox_sync.revision if mailbox_sync is not None else 0):
        return
    if snapshot_or_failure == FailureKind.TEMPORARY:
        if episode is None:
            episode = recovery.build_recovery_episode(
                task, grant, recovery.IMAP, now, snapshot_or_failure, row.id
            )
            session.add(episode)
        due = await recovery.record_recovery_failure(
            session, episode, now, snapshot_or_failure
        )
        update_occurrence_status(row, "retry_wait", now, ready_at=due)
    elif isinstance(snapshot_or_failure, FailureKind):
        if episode is not None:
            episode.last_failed_at = now
            recovery.close_recovery_episode(episode, now, snapshot_or_failure)
        hold_scheduled_task(task, grant, now, snapshot_or_failure)
        update_occurrence_status(row, "failed", now, snapshot_or_failure)
    else:
        await _persist_mailbox_snapshot(
            session, task, grant, row, mailbox_sync, snapshot_or_failure, now
        )
        if episode is not None and episode.occurrence_id == row.id:
            if row.status in {"failed", "review_required"}:
                episode.last_failed_at = now
                recovery.close_recovery_episode(
                    episode, now, row.reason or "email_protocol"
                )
            else:
                task.next_due_at = due_slots(task.schedule(), row.due_at, now).next_due
                await recovery.record_recovery_success(session, episode, now)
    LOG.info(
        "actor=%s task=%s occurrence=%s operation=email_read result=%s",
        row.actor_id,
        row.task_id,
        row.id,
        snapshot_or_failure
        if isinstance(snapshot_or_failure, FailureKind)
        else row.reason or "batch_prepared",
    )


async def _persist_mailbox_snapshot(
    session: AsyncSession,
    task: TaskRow,
    grant: GrantRow,
    row: OccurrenceRow,
    mailbox_sync: MailboxSyncRow | None,
    snapshot: MailboxSnapshot,
    now: datetime,
) -> None:
    assert task.email_account_id is not None
    confirmed_reset = (
        mailbox_sync is not None
        and mailbox_sync.reset_uidvalidity == snapshot.uidvalidity
    )
    if (
        not 1 <= snapshot.uidvalidity <= UID_MAX
        or not 0 <= snapshot.scanned_through <= UID_MAX
    ):
        hold_scheduled_task(task, grant, now, FailureKind.PROTOCOL)
        update_occurrence_status(row, "failed", now, FailureKind.PROTOCOL)
        return
    if (
        mailbox_sync is not None
        and not confirmed_reset
        and (
            mailbox_sync.uidvalidity != snapshot.uidvalidity
            or mailbox_sync.reset_uidvalidity is not None
            or snapshot.scanned_through < mailbox_sync.scanned_through
        )
    ):
        mailbox_sync.observed_uidvalidity = snapshot.uidvalidity
        mailbox_sync.reset_uidvalidity = None
        mailbox_sync.revision += 1
        mailbox_sync.updated_at = now
        hold_scheduled_task(task, grant, now, "email_namespace")
        update_occurrence_status(row, "review_required", now, "email_namespace")
        return
    establishing_baseline = mailbox_sync is None or confirmed_reset
    first_new_uid = (
        mailbox_sync.scanned_through + 1
        if mailbox_sync is not None and not establishing_baseline
        else 1
    )
    if (
        (establishing_baseline and snapshot.uids)
        or (
            not establishing_baseline
            and snapshot.scanned_through - first_new_uid >= WINDOW
        )
        or any(
            not first_new_uid <= uid <= snapshot.scanned_through
            for uid in snapshot.uids
        )
        or tuple(sorted(set(snapshot.uids))) != snapshot.uids
    ):
        hold_scheduled_task(task, grant, now, FailureKind.PROTOCOL)
        update_occurrence_status(row, "failed", now, FailureKind.PROTOCOL)
        return
    if mailbox_sync is None:
        mailbox_sync = MailboxSyncRow(
            task_id=task.id,
            account_id=task.email_account_id,
            mailbox="INBOX",
            revision=0,
        )
        session.add(mailbox_sync)
    mailbox_sync.uidvalidity = snapshot.uidvalidity
    classification_authorized = grant.action == CLASSIFY_AND_NOTIFY
    stage_classification = (
        classification_authorized
        and not await recovery.classification_recovery_is_stopped(
            session, task.id, grant.id
        )
    )
    new_message_uids = (
        snapshot.uids[:BATCH_SIZE] if stage_classification else snapshot.uids
    )
    scanned_through = (
        new_message_uids[-1]
        if len(new_message_uids) < len(snapshot.uids)
        else snapshot.scanned_through
    )
    mailbox_sync.scanned_through = scanned_through
    mailbox_sync.revision += 1
    mailbox_sync.updated_at = now
    mailbox_sync.observed_uidvalidity = None
    mailbox_sync.reset_uidvalidity = None
    if stage_classification and new_message_uids:
        new_message_uids = await _unclassified_snapshot_uids(
            session, task.email_account_id, snapshot.uidvalidity, new_message_uids
        )
    if not new_message_uids:
        update_occurrence_status(
            row,
            "completed",
            now,
            "email_baseline" if establishing_baseline else "email_empty",
        )
        return
    batch_id = uuid4()
    session.add(
        MailBatchRow(
            id=batch_id,
            classification_grant_id=grant.id if classification_authorized else None,
            task_id=task.id,
            account_id=task.email_account_id,
            originating_occurrence_id=row.id,
            uidvalidity=snapshot.uidvalidity,
            scan_from=first_new_uid,
            scan_through=scanned_through,
            message_count=len(new_message_uids),
            pending_uids=list(new_message_uids),
            status="pending",
            attempt_count=0,
            updated_at=now,
        )
    )

    if stage_classification:
        # Insert the batch before its classification rows within this transaction.
        await session.flush()
        session.add_all(
            EmailClassificationRow(
                task_id=task.id,
                account_id=task.email_account_id,
                batch_id=batch_id,
                uidvalidity=snapshot.uidvalidity,
                uid=uid,
                status="pending",
                attempt_count=0,
            )
            for uid in new_message_uids
        )


async def _unclassified_snapshot_uids(
    session: AsyncSession, account_id: UUID, uidvalidity: int, uids: tuple[int, ...]
) -> tuple[int, ...]:
    # finish_email_read owns the account lock, including for unseen sources.
    # The cursor covers the entire bounded scan, even on a complete overlap.
    source = EmailMessageSourceRow
    sources = (
        await session.scalars(
            select(source)
            .where(
                source.account_id == account_id,
                source.folder == "INBOX",
                source.uidvalidity == uidvalidity,
                source.uid.in_(uids),
            )
            .order_by(source.id)
            .with_for_update()
        )
    ).all()
    if not sources:
        return uids
    result = EmailClassificationRow
    outcomes = (
        await session.execute(
            select(result.source_id, result.canonical, result.status)
            .where(result.source_id.in_([s.id for s in sources]))
            .order_by(result.source_id, result.result_id)
            .with_for_update()
        )
    ).all()
    # Reuse completed results in place. Never transfer an unfinished claim or
    # recreate a notice under a different grant. Preserve ambiguous evidence.
    canonical = {row.source_id: row.status for row in outcomes if row.canonical}
    existing = {row.source_id for row in outcomes}
    occupied = set()
    for message in sources:
        if message.id in existing and message.disposition == "discovered":
            status = canonical.get(message.id)
            message.disposition = (
                status
                if status in ("pending", "classified", "unclassified")
                else "held"
            )
        if message.disposition != "discovered":
            occupied.add(message.uid)
    return tuple(uid for uid in uids if uid not in occupied)


async def _prepare_classification_notice(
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
    if len(outcomes) != batch.message_count or any(
        not item.canonical for item in outcomes
    ):
        settle_notification_batch(batch, "failed", now, "classification_state_invalid")
        update_occurrence_status(row, "failed", now, "classification_state_invalid")
        return None
    unsettled = [item for item in outcomes if item.status in {"pending", "submitting"}]
    if unsettled:
        ready = min(item.ready_at or now for item in unsettled)
        update_occurrence_status(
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


async def record_notification_dispatch(
    session: AsyncSession,
    task: TaskRow,
    grant: GrantRow,
    account: LockedEmailAccount,
    row: OccurrenceRow,
    claim: Claim,
    now: datetime,
) -> Dispatch | None:
    batch = await lock_pending_notification_batch(session, task.id)
    if batch is None or batch.status != "pending" or batch.account_id != account.id:
        return None
    notice = EmailNotice(account.alias, batch.message_count)
    if batch.classification_grant_id is not None:
        if (
            grant.action != CLASSIFY_AND_NOTIFY
            or batch.classification_grant_id != grant.id
        ):
            settle_notification_batch(batch, "canceled", now, Reason.GRANT_REVOKED)
            update_occurrence_status(row, "canceled", now, Reason.GRANT_REVOKED)
            return None
        if await recovery.lock_recovery_episode_and_close_if_stale(
            session, task, grant, recovery.CLASSIFICATION, now
        ) is None and not await recovery.classification_recovery_is_stopped(
            session, task.id, grant.id
        ):
            classified = await _prepare_classification_notice(
                session, batch, row, account.alias, now
            )
            if classified is None:
                return None
            notice = classified
    elif grant.action == CLASSIFY_AND_NOTIFY:
        update_occurrence_status(row, "canceled", now, Reason.GRANT_REVOKED)
        return None
    budget = float(OWNERSHIP_SECONDS)
    if batch.first_dispatch_at is None:
        try:
            due = due_slots(task.schedule(), row.due_at, now).due
        except InvalidSchedule:
            hold_scheduled_task(task, grant, now, Reason.SCHEDULE_INVALID)
            update_occurrence_status(row, "failed", now, Reason.SCHEDULE_INVALID)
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
            update_occurrence_status(row, "missed", now, Reason.SUPERSEDED)
            return None
    else:
        budget = min(
            budget, (batch.first_dispatch_at + RETRY_WINDOW - now).total_seconds()
        )
    if budget <= 0 or batch.attempt_count >= MAX_ATTEMPTS:
        hold_scheduled_task(task, grant, now, Reason.RETRY_EXHAUSTED)
        settle_notification_batch(batch, "failed", now, Reason.RETRY_EXHAUSTED)
        update_occurrence_status(row, "failed", now, Reason.RETRY_EXHAUSTED)
        return None
    if batch.ready_at is not None and batch.ready_at > now:
        update_occurrence_status(row, "retry_wait", now, ready_at=batch.ready_at)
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


def settle_notification_batch(
    batch: MailBatchRow, status: str, now: datetime, reason: str | None = None
) -> None:
    batch.status = status
    batch.updated_at = now
    batch.ready_at = None
    batch.pending_uids = None
    batch.reason = reason


def persist_notification_outcome(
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
            settle_notification_batch(batch, "delivered", now)
            update_occurrence_status(row, "delivered", now)
            return
        kind, reason = ResultKind.UNCERTAIN, Reason.DELIVERY_UNKNOWN
    attempt.status = kind
    attempt.reason = reason
    active = grant is not None and mailbox_access_is_authorized(
        task, grant, account, row, WorkerIdentity(row.actor_id, grant.bot_id)
    )
    if kind == ResultKind.UNCERTAIN:
        if active:
            hold_scheduled_task(task, grant, now, reason)
        settle_notification_batch(batch, "uncertain", now, reason)
        update_occurrence_status(row, "review_required", now, reason)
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
                update_occurrence_status(row, "retry_wait", now, ready_at=retry)
            else:
                update_occurrence_status(row, "canceled", now, Reason.GRANT_REVOKED)
            return
        reason = Reason.RETRY_EXHAUSTED if task is not None else Reason.GRANT_REVOKED
    if active:
        hold_scheduled_task(task, grant, now, reason)
    settle_notification_batch(batch, "failed", now, reason)
    update_occurrence_status(row, "failed", now, reason)
