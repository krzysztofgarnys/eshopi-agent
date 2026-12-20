"""Durable recovery state for already authorized recurring mail work."""

from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, exists, insert, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from eshopi_agent.shared.conversational_replies import ResultNotificationRow
from eshopi_agent.shared.email_recovery import CLASSIFICATION as CLASSIFICATION
from eshopi_agent.shared.email_recovery import IMAP as IMAP
from eshopi_agent.shared.email_recovery import ONGOING, SUCCESS
from eshopi_agent.shared.email_recovery import matches as matches
from eshopi_agent.shared.rows import (
    EmailAccountRow,
    GrantRow,
    RecoveryEpisodeRow,
    TaskRow,
)
from eshopi_agent.shared.tasks import (
    CLASSIFY_AND_NOTIFY,
    EMAIL_MONITOR,
    READ_AND_NOTIFY,
    State,
)
from eshopi_agent.worker.retry_policy import retry_at

CLASSIFICATION_CLAIM = "classification_recovery"


def live_scope() -> ColumnElement[bool]:
    ep = RecoveryEpisodeRow
    return exists(
        select(TaskRow.id)
        .join(GrantRow, GrantRow.task_id == TaskRow.id)
        .join(EmailAccountRow, EmailAccountRow.id == TaskRow.email_account_id)
        .where(
            TaskRow.id == ep.task_id,
            TaskRow.task_type == EMAIL_MONITOR,
            TaskRow.state == State.ENABLED,
            TaskRow.owner_id == ep.actor_id,
            GrantRow.id == ep.grant_id,
            GrantRow.actor_id == ep.actor_id,
            GrantRow.bot_id == ep.bot_id,
            GrantRow.chat_id == ep.chat_id,
            GrantRow.email_account_id == ep.account_id,
            GrantRow.account_generation == ep.account_generation,
            GrantRow.held_at.is_(None),
            EmailAccountRow.id == ep.account_id,
            EmailAccountRow.enabled.is_(True),
            EmailAccountRow.authorization_generation == ep.account_generation,
            or_(
                GrantRow.action == CLASSIFY_AND_NOTIFY,
                and_(ep.operation == IMAP, GrantRow.action == READ_AND_NOTIFY),
            ),
        )
        .correlate(ep)
    )


async def active(
    session: AsyncSession, task: TaskRow, grant: GrantRow, operation: str, now: datetime
) -> RecoveryEpisodeRow | None:
    row = await session.scalar(
        select(RecoveryEpisodeRow)
        .where(
            RecoveryEpisodeRow.task_id == task.id,
            RecoveryEpisodeRow.operation == operation,
            RecoveryEpisodeRow.state == "active",
        )
        .with_for_update()
    )
    if row is not None and row.grant_id != grant.id:
        close(row, now, "scope_denied")
        await session.flush()
        return None
    return row


async def classification_stopped(
    session: AsyncSession, task_id: UUID, grant_id: UUID
) -> bool:
    return bool(
        await session.scalar(
            select(
                exists().where(
                    RecoveryEpisodeRow.task_id == task_id,
                    RecoveryEpisodeRow.grant_id == grant_id,
                    RecoveryEpisodeRow.operation == CLASSIFICATION,
                    RecoveryEpisodeRow.state == "stopped",
                    RecoveryEpisodeRow.safe_reason == "classification_configuration",
                )
            )
        )
    )


def make_episode(
    task: TaskRow,
    grant: GrantRow,
    operation: str,
    now: datetime,
    reason: str,
    occurrence_id: UUID | None = None,
) -> RecoveryEpisodeRow:
    assert task.email_account_id is not None and grant.account_generation is not None
    return RecoveryEpisodeRow(
        id=uuid4(),
        task_id=task.id,
        occurrence_id=occurrence_id,
        account_id=task.email_account_id,
        grant_id=grant.id,
        account_generation=grant.account_generation,
        actor_id=grant.actor_id,
        bot_id=grant.bot_id,
        chat_id=grant.chat_id,
        operation=operation,
        state="active",
        safe_reason=reason,
        failure_count=0,
        retry_count=0,
        first_failed_at=now,
        last_failed_at=now,
    )


async def failed(
    session: AsyncSession,
    episode: RecoveryEpisodeRow,
    now: datetime,
    reason: str,
    provider_delay: timedelta = timedelta(),
) -> datetime:
    episode.last_failed_at = now
    episode.safe_reason = reason
    episode.failure_count += 1
    due = retry_at(now, episode.failure_count, provider_delay)
    episode.next_retry_at = due
    episode.claim_token = None
    episode.lease_until = None
    if episode.failure_count == 3:
        await enroll(session, episode, ONGOING, now)
    return due


def close(
    episode: RecoveryEpisodeRow, now: datetime, reason: str | None = None
) -> None:
    episode.state = "recovered" if reason is None else "stopped"
    if reason is None:
        episode.recovered_at = now
    else:
        episode.safe_reason = reason
    episode.closed_at = now
    episode.next_retry_at = None
    episode.claim_token = None
    episode.lease_until = None


async def recovered(
    session: AsyncSession, episode: RecoveryEpisodeRow, now: datetime
) -> None:
    close(episode, now)
    if episode.failure_count >= 3:
        await enroll(session, episode, SUCCESS, now)


async def enroll(
    session: AsyncSession, episode: RecoveryEpisodeRow, kind: str, now: datetime
) -> None:
    await session.execute(
        insert(ResultNotificationRow)
        .inline()
        .values(
            id=uuid4(),
            source_kind=kind,
            source_id=episode.id,
            actor_id=episode.actor_id,
            bot_id=episode.bot_id,
            chat_id=episode.chat_id,
            locale="en",
            state="pending",
            created_at=now,
        )
    )


async def maintain(session: AsyncSession, now: datetime) -> None:
    rows = (
        await session.scalars(
            select(RecoveryEpisodeRow)
            .where(RecoveryEpisodeRow.state == "active", ~live_scope())
            .order_by(RecoveryEpisodeRow.first_failed_at, RecoveryEpisodeRow.id)
            .limit(100)
            .with_for_update(skip_locked=True)
        )
    ).all()
    for row in rows:
        close(row, now, "scope_denied")
