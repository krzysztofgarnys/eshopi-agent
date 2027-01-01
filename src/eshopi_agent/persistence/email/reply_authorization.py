"""Revalidate scoped email reply permissions in monitor lock order."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.persistence.email.account_models import (
    EmailAccountRow,
    LockedEmailAccount,
    lock_email_account,
)
from eshopi_agent.persistence.email.monitoring_models import MailboxSyncRow
from eshopi_agent.persistence.email.reply_models import (
    ReplyAIGrantRow,
    ReplyScopeColumns,
    ReplySourceColumns,
)
from eshopi_agent.persistence.tasks.models import (
    GrantRow,
    TaskRow,
)
from eshopi_agent.shared.tasks import (
    CLASSIFY_AND_NOTIFY,
    EMAIL_MONITOR,
    READ_AND_NOTIFY,
)

MONITOR_ACTIONS = (READ_AND_NOTIFY, CLASSIFY_AND_NOTIFY)


async def monitor_for_alias(
    session: AsyncSession, actor: int, chat: int, bot: int, alias: str
) -> GrantRow | None:
    results = await session.scalars(
        select(GrantRow)
        .join(TaskRow, TaskRow.id == GrantRow.task_id)
        .join(EmailAccountRow, EmailAccountRow.id == GrantRow.email_account_id)
        .where(
            EmailAccountRow.alias == alias,
            EmailAccountRow.enabled,
            EmailAccountRow.authorization_generation == GrantRow.account_generation,
            GrantRow.actor_id == actor,
            GrantRow.chat_id == chat,
            GrantRow.bot_id == bot,
            GrantRow.action.in_(MONITOR_ACTIONS),
            GrantRow.held_at.is_(None),
            TaskRow.owner_id == actor,
            TaskRow.task_type == EMAIL_MONITOR,
            TaskRow.state == "enabled",
        )
    )
    return results.one_or_none()


async def locked_monitor(
    session: AsyncSession,
    *,
    task_id: UUID,
    grant_id: UUID,
    account_id: UUID,
    generation: int,
    actor: int,
    chat: int,
    bot: int,
    uidvalidity: int | None = None,
) -> LockedEmailAccount | None:
    task = await session.get(
        TaskRow, task_id, with_for_update=True, populate_existing=True
    )
    if (
        task is None
        or task.email_account_id != account_id
        or task.owner_id != actor
        or task.task_type != EMAIL_MONITOR
        or task.state != "enabled"
    ):
        return None
    grant = await session.get(
        GrantRow, task_id, with_for_update=True, populate_existing=True
    )
    if (
        grant is None
        or grant.id != grant_id
        or grant.action not in MONITOR_ACTIONS
        or grant.held_at is not None
        or (grant.actor_id, grant.chat_id, grant.bot_id) != (actor, chat, bot)
        or grant.email_account_id != account_id
        or grant.account_generation != generation
    ):
        return None
    account = await lock_email_account(session, account_id)
    if (
        account is None
        or not account.enabled
        or account.authorization_generation != generation
    ):
        return None
    if uidvalidity is not None:
        sync = await session.get(MailboxSyncRow, task_id, populate_existing=True)
        if (
            sync is not None
            and (sync.observed_uidvalidity or sync.uidvalidity) != uidvalidity
        ):
            return None
    return account


async def locked_source(
    session: AsyncSession, row: ReplySourceColumns, uidvalidity: int | None = None
) -> LockedEmailAccount | None:
    if row.mailbox != "INBOX" or row.task_id is None or row.monitor_grant_id is None:
        return None
    return await locked_monitor(
        session,
        task_id=row.task_id,
        grant_id=row.monitor_grant_id,
        account_id=row.account_id,
        generation=row.account_generation,
        actor=row.actor_id,
        chat=row.chat_id,
        bot=row.bot_id,
        uidvalidity=uidvalidity,
    )


async def active_grant(
    session: AsyncSession, row: ReplyScopeColumns, grant_id: UUID | None = None
) -> ReplyAIGrantRow | None:
    # The caller holds the account lock. All policy writers acquire that same lock
    # before touching grant rows, so Workers need only read access to policy data.
    statement = select(ReplyAIGrantRow).where(
        ReplyAIGrantRow.actor_id == row.actor_id,
        ReplyAIGrantRow.chat_id == row.chat_id,
        ReplyAIGrantRow.bot_id == row.bot_id,
        ReplyAIGrantRow.account_id == row.account_id,
        ReplyAIGrantRow.account_generation == row.account_generation,
        ReplyAIGrantRow.mailbox == row.mailbox,
        ReplyAIGrantRow.revoked_at.is_(None),
    )
    if grant_id is not None:
        statement = statement.where(ReplyAIGrantRow.id == grant_id)
    return (
        await session.scalars(statement.execution_options(populate_existing=True))
    ).one_or_none()
