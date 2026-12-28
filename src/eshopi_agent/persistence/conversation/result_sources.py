"""Retrieve result data under the caller's notification dispatch transaction."""

from collections.abc import Sequence
from datetime import datetime
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.persistence.conversation.models import ResultNotificationRow
from eshopi_agent.persistence.conversation.result_notifications import Notice
from eshopi_agent.persistence.email.account_models import (
    EmailAccountRow,
    lock_email_account,
)
from eshopi_agent.persistence.email.monitoring_models import RecoveryEpisodeRow
from eshopi_agent.persistence.email.reply_models import (
    ReplyDraftPayloadRow,
    ReplyDraftRow,
    ReplyOperationRow,
    ReplyReferenceRow,
)
from eshopi_agent.persistence.email.reply_requests import (
    has_scope,
    reply_source_is_authorized,
)
from eshopi_agent.persistence.email.sender import load_enabled_sender
from eshopi_agent.persistence.tasks.models import (
    GrantRow,
    TaskRow,
)
from eshopi_agent.shared.email_recovery import ONGOING, SUCCESS, matches


async def load_reply_operation_result(
    session: AsyncSession, notice: Notice
) -> tuple[ReplyOperationRow, str | None] | Literal["unavailable"] | None:
    """Distinguish a missing scoped source from one whose authorization lapsed."""
    operation = await session.get(ReplyOperationRow, notice.source_id)
    if operation is None or not has_scope(operation, notice.scope):
        return None
    if not await reply_source_is_authorized(
        session,
        operation,
        notice.scope,
        operation.uidvalidity,
        operation.reply_ai_grant_id,
    ):
        return "unavailable"
    account_alias = await session.scalar(
        select(EmailAccountRow.alias).where(EmailAccountRow.id == operation.account_id)
    )
    return operation, account_alias


async def load_discovered_references(
    session: AsyncSession, notice: Notice, operation: ReplyOperationRow, now: datetime
) -> Sequence[ReplyReferenceRow]:
    return (
        await session.scalars(
            select(ReplyReferenceRow)
            .where(
                ReplyReferenceRow.operation_id == operation.id,
                ReplyReferenceRow.expires_at > now,
                ReplyReferenceRow.actor_id == notice.scope.actor,
                ReplyReferenceRow.chat_id == notice.scope.chat,
                ReplyReferenceRow.bot_id == notice.scope.bot,
                ReplyReferenceRow.account_id == operation.account_id,
            )
            .order_by(ReplyReferenceRow.uid.desc())
            .limit(10)
        )
    ).all()


async def load_exact_draft_result(
    session: AsyncSession, notice: Notice, operation: ReplyOperationRow, now: datetime
) -> tuple[ReplyDraftRow, ReplyDraftPayloadRow, str | None] | Literal["changed"] | None:
    """Lock the draft and read its payload only for the exact authorized revision."""
    draft = (
        await session.get(ReplyDraftRow, operation.draft_id)
        if operation.draft_id
        else None
    )
    if (
        draft is None
        or not has_scope(draft, notice.scope)
        or draft.account_id != operation.account_id
    ):
        return None
    await session.refresh(draft, with_for_update=True)
    if (
        draft.state != "open"
        or draft.revision != operation.result_draft_revision
        or draft.expires_at <= now
        or draft.reply_ai_grant_id != operation.reply_ai_grant_id
    ):
        return "changed"
    payload = await session.get(ReplyDraftPayloadRow, draft.id)
    if payload is None:
        return None
    sender = await load_enabled_sender(session, account_id=draft.account_id)
    return draft, payload, sender.from_address if sender else None


async def load_recovery_notice_result(
    session: AsyncSession, notice: Notice
) -> tuple[RecoveryEpisodeRow, str] | None:
    """Recheck the recurring grant and expose recovery only after a delivered outage."""
    episode = await session.get(RecoveryEpisodeRow, notice.source_id)
    if episode is None or (episode.actor_id, episode.chat_id, episode.bot_id) != (
        notice.scope.actor,
        notice.scope.chat,
        notice.scope.bot,
    ):
        return None
    task = await session.get(TaskRow, episode.task_id, with_for_update=True)
    grant = await session.get(GrantRow, episode.task_id, with_for_update=True)
    account = await lock_email_account(session, episode.account_id)
    await session.refresh(episode)
    if (
        task is None
        or grant is None
        or account is None
        or not matches(episode, task, grant, account)
    ):
        return None
    if notice.kind == ONGOING and episode.state == "active":
        return episode, account.alias
    if notice.kind == SUCCESS and episode.state == "recovered":
        delivered_outage_notice = await session.scalar(
            select(ResultNotificationRow.id).where(
                ResultNotificationRow.source_id == episode.id,
                ResultNotificationRow.source_kind == ONGOING,
                ResultNotificationRow.state == "delivered",
            )
        )
        if delivered_outage_notice is not None:
            return episode, account.alias
    return None
