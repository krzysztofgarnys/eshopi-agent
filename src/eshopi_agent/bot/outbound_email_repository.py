"""Read approved sender metadata and durably queue one confirmed email."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, delete, insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.bot.result_notification_repository import enroll
from eshopi_agent.bot.tools import Scope
from eshopi_agent.persistence.email.draft_feedback import clear_feedback_comment
from eshopi_agent.shared.database import PostgresStore, database_now
from eshopi_agent.shared.email_reply import (
    ReplyDraftPayloadRow,
    ReplyDraftRow,
    ReplyThread,
)
from eshopi_agent.shared.email_reply_authorization import active_grant, locked_source
from eshopi_agent.shared.outbound_email import (
    ApprovedEmail,
    EmailState,
    EmailStatus,
    MessageContent,
    SenderIdentity,
)
from eshopi_agent.shared.rows import (
    EmailAccountRow,
    LockedEmailAccount,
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
    session: AsyncSession, *, alias: str | None = None, account_id: UUID | None = None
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
            EmailAccountRow.enabled,
            SmtpProfileRow.enabled,
        )
    )
    if alias is not None:
        statement = statement.where(EmailAccountRow.alias == alias)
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


def approved_reply(
    draft: ReplyDraftRow,
    payload: ReplyDraftPayloadRow,
    sender: SenderIdentity,
    *,
    locale: Literal["en", "pl"] | None = None,
) -> ApprovedEmail | None:
    if (
        sender.account_id != draft.account_id
        or sender.authorization_generation != draft.account_generation
        or not payload.recipient
        or not payload.subject
        or not payload.in_reply_to
        or not payload.references
    ):
        return None
    return ApprovedEmail(
        sender=sender,
        content=MessageContent(
            recipients=(payload.recipient,),
            subject=payload.subject,
            body=payload.body,
            thread=ReplyThread(payload.in_reply_to, tuple(payload.references)),
        ),
        reply_draft_id=draft.id,
        reply_revision=draft.revision,
        reply_grant_id=draft.reply_ai_grant_id,
        reply_locale=locale,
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
    def __init__(self, url: URL, *, notifications: bool = False) -> None:
        super().__init__(url)
        self._notifications = notifications

    async def sender(self, alias: str) -> SenderIdentity | None:
        try:
            async with self._session() as session:
                return await _sender(session, alias=alias)
        except (SQLAlchemyError, ValueError):
            raise StoreUnavailable from None

    async def reply_sender(self, account_id: UUID) -> SenderIdentity | None:
        try:
            async with self._session() as session:
                return await _sender(session, account_id=account_id)
        except (SQLAlchemyError, ValueError):
            raise StoreUnavailable from None

    async def _locked_reply(
        self, session: AsyncSession, scope: Scope, email: ApprovedEmail
    ) -> tuple[LockedEmailAccount | None, ReplyDraftRow | None]:
        draft = await session.get(ReplyDraftRow, email.reply_draft_id)
        if draft is None or (draft.actor_id, draft.chat_id, draft.bot_id) != (
            scope.actor,
            scope.chat,
            scope.bot,
        ):
            return None, None
        account = await locked_source(session, draft, draft.uidvalidity)
        if (
            account is None
            or await active_grant(session, draft, draft.reply_ai_grant_id) is None
        ):
            return None, None
        await session.refresh(draft, with_for_update=True)
        return account, draft

    async def enqueue(
        self, scope: Scope, key: str, email: ApprovedEmail
    ) -> QueueResult:
        sender = email.sender
        job_id = uuid4()
        try:
            async with self._session.begin() as session:
                draft = None
                if email.reply_draft_id is not None:
                    account, draft = await self._locked_reply(session, scope, email)
                else:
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
                if email.reply_draft_id is not None:
                    if draft is None:
                        return QueueResult(None, "authorization_changed")
                    linked = await session.scalar(
                        select(OutboundJobRow.id).where(
                            OutboundJobRow.reply_draft_id == draft.id, *_scope(scope)
                        )
                    )
                    if linked is not None:
                        return QueueResult(linked, "queued")
                    payload = await session.get(ReplyDraftPayloadRow, draft.id)
                    if (
                        draft.state != "open"
                        or draft.expires_at <= await database_now(session)
                        or payload is None
                        or approved_reply(
                            draft, payload, sender, locale=email.reply_locale
                        )
                        != email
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
                reply_job = {"reply_draft_id": draft.id} if draft is not None else {}
                thread = email.content.thread
                reply_payload = (
                    {
                        "in_reply_to": thread.parent,
                        "references": list(thread.references),
                    }
                    if thread
                    else {}
                )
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
                        **reply_job,
                    )
                )
                await session.execute(
                    insert(OutboundPayloadRow).values(
                        job_id=job_id,
                        from_address=sender.from_address,
                        recipients=list(email.content.recipients),
                        subject=email.content.subject,
                        body=email.content.body,
                        **reply_payload,
                    )
                )
                if draft is not None:
                    await clear_feedback_comment(session, draft.id, draft.revision)
                    if self._notifications:
                        enroll(
                            session,
                            scope,
                            "reply_delivery",
                            job_id,
                            email.reply_locale or "en",
                            now,
                        )
                    draft.state = "queued"
                    draft.updated_at = now
                    await session.execute(
                        delete(ReplyDraftPayloadRow).where(
                            ReplyDraftPayloadRow.draft_id == draft.id
                        )
                    )
            return QueueResult(job_id, "queued")
        except (SQLAlchemyError, ValueError):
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
