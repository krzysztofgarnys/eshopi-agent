"""Read approved sender metadata and durably queue one confirmed email."""

from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.bot.tools import Scope
from eshopi_agent.shared.database import PostgresStore, database_now
from eshopi_agent.shared.outbound_email import (
    ApprovedEmail,
    EmailState,
    EmailStatus,
    SenderIdentity,
)
from eshopi_agent.shared.rows import (
    EmailAccountRow,
    OutboundJobRow,
    OutboundPayloadRow,
    ReceiptRow,
    SmtpProfileRow,
    lock_email_account,
)
from eshopi_agent.shared.tasks import StoreUnavailable


@dataclass(frozen=True)
class QueueResult:
    id: UUID | None
    outcome: str


@dataclass(frozen=True)
class StatusResult:
    status: EmailStatus | None


async def _sender(
    session: AsyncSession, *, alias: str, account_id: UUID | None = None
) -> SenderIdentity | None:
    statement = (
        select(
            EmailAccountRow.id,
            EmailAccountRow.alias,
            EmailAccountRow.authorization_generation,
            SmtpProfileRow.from_address,
            SmtpProfileRow.revision,
            SmtpProfileRow.credential_revision,
        )
        .join(SmtpProfileRow, SmtpProfileRow.account_id == EmailAccountRow.id)
        .where(
            EmailAccountRow.alias == alias,
            EmailAccountRow.enabled,
            SmtpProfileRow.enabled,
        )
    )
    if account_id is not None:
        statement = statement.where(EmailAccountRow.id == account_id)
    row = (await session.execute(statement)).one_or_none()
    if row is None:
        return None
    return SenderIdentity(
        account_id=row.id,
        alias=row.alias,
        from_address=row.from_address,
        authorization_generation=row.authorization_generation,
        profile_revision=row.revision,
        credential_revision=row.credential_revision,
    )


def _scope(scope: Scope) -> tuple[ColumnElement[bool], ...]:
    return (
        OutboundJobRow.actor_id == scope.actor,
        OutboundJobRow.chat_id == scope.chat,
        OutboundJobRow.bot_id == scope.bot,
    )


async def _receipt(session: AsyncSession, scope: Scope, key: str) -> UUID | None:
    return (
        await session.scalars(
            select(OutboundJobRow.id).where(
                OutboundJobRow.receipt_key == key, *_scope(scope)
            )
        )
    ).one_or_none()


class PostgresOutboundQueue(PostgresStore):
    async def sender(self, alias: str) -> SenderIdentity | None:
        try:
            async with self._session() as session:
                return await _sender(session, alias=alias)
        except (SQLAlchemyError, ValueError):
            raise StoreUnavailable from None

    async def enqueue(
        self, scope: Scope, key: str, email: ApprovedEmail
    ) -> QueueResult:
        sender = email.sender
        job_id = uuid4()
        try:
            async with self._session.begin() as session:
                account = await lock_email_account(session, sender.account_id)
                existing = await _receipt(session, scope, key)
                if existing is not None:
                    return QueueResult(existing, "queued")
                if (
                    account is None
                    or await _sender(
                        session, alias=sender.alias, account_id=sender.account_id
                    )
                    != sender
                ):
                    return QueueResult(None, "authorization_changed")
                receipt = await session.scalar(
                    pg_insert(ReceiptRow)
                    .values(delivery_key=key)
                    .on_conflict_do_nothing()
                    .returning(ReceiptRow.delivery_key)
                )
                if receipt is None:
                    existing = await _receipt(session, scope, key)
                    return QueueResult(
                        existing, "queued" if existing else "already_processed"
                    )
                now = await database_now(session)
                await session.execute(
                    insert(OutboundJobRow).values(
                        id=job_id,
                        receipt_key=key,
                        actor_id=scope.actor,
                        chat_id=scope.chat,
                        bot_id=scope.bot,
                        account_id=sender.account_id,
                        account_generation=sender.authorization_generation,
                        profile_revision=sender.profile_revision,
                        credential_revision=sender.credential_revision,
                        state=EmailState.QUEUED,
                        created_at=now,
                        updated_at=now,
                        eligible_until=now + timedelta(minutes=15),
                    )
                )
                await session.execute(
                    insert(OutboundPayloadRow).values(
                        job_id=job_id,
                        from_address=sender.from_address,
                        recipients=list(email.content.recipients),
                        subject=email.content.subject,
                        body=email.content.body,
                    )
                )
            return QueueResult(job_id, "queued")
        except SQLAlchemyError:
            try:
                async with self._session() as session:
                    saved = await _receipt(session, scope, key)
                    if saved is not None:
                        return QueueResult(saved, "queued")
            except SQLAlchemyError:
                pass
            return QueueResult(None, "unverified")

    async def status(self, scope: Scope, job_id: UUID) -> StatusResult:
        try:
            async with self._session() as session:
                row = (
                    await session.execute(
                        select(
                            OutboundJobRow.id,
                            OutboundJobRow.state,
                            OutboundJobRow.safe_reason,
                            OutboundJobRow.created_at,
                            OutboundJobRow.updated_at,
                            OutboundJobRow.settled_at,
                        ).where(OutboundJobRow.id == job_id, *_scope(scope))
                    )
                ).one_or_none()
                if row is None:
                    return StatusResult(None)
                return StatusResult(
                    EmailStatus(
                        id=row.id,
                        state=EmailState(row.state),
                        safe_reason=row.safe_reason,
                        created_at=row.created_at,
                        updated_at=row.updated_at,
                        settled_at=row.settled_at,
                    )
                )
        except (SQLAlchemyError, ValueError):
            raise StoreUnavailable from None
