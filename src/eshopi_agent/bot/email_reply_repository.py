"""Telegram-facing reply requests and draft lifecycle transitions."""

import re
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.bot.conversation_context_repository import Target, row_scope
from eshopi_agent.bot.result_notification_repository import enroll
from eshopi_agent.bot.task_confirmation import Origin
from eshopi_agent.bot.tools import Scope
from eshopi_agent.shared.conversational_replies import ConversationViewRow
from eshopi_agent.shared.database import PostgresStore, database_now
from eshopi_agent.shared.email_reply import (
    FEEDBACK_COMMENT_LIMIT,
    FEEDBACK_REASONS,
    DraftFeedbackRow,
    ReplyAIGrantRow,
    ReplyDraftPayloadRow,
    ReplyDraftRow,
    ReplyOperationInputRow,
    ReplyOperationRow,
    ReplyReferenceRow,
    ReplyScopeColumns,
    ReplySourceColumns,
    clear_feedback_comment,
    source_columns,
)
from eshopi_agent.shared.email_reply_authorization import (
    active_grant,
    locked_source,
    monitor_for_alias,
)
from eshopi_agent.shared.outbound_email import safe_content
from eshopi_agent.shared.rows import (
    EmailAccountRow,
    OutboundJobRow,
    ReceiptRow,
    lock_email_account,
)

NO_MATCH = "No eligible email reply item matched that reference."
_PRIVATE_COMMENT = re.compile(
    r"(?im)^\s*(?:>|(?:from|to|cc|bcc|subject|date|sent|od|do|temat):)"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:password|passcode|otp|api[ _-]?key|"
    r"secret|access token|hasło|klucz)\s*[:=]|\b(?:sk-|gh[pousr]_|github_pat_)[a-z0-9_-]{16,}"
    r"|\b\d{7,12}:[a-z0-9_-]{28,}\b|(?<!\w)[a-z0-9_-]{43}=(?!\w)"
    r"|\b(?:akia|asia)[a-z0-9]{16}\b|\b(?:bearer|basic)\s+[a-z0-9+/_.=-]{16,}"
    r"|\w[\w.+-]*@[\w.-]+\.[a-z]{2,}|://"
)

type FeedbackOutcome = Literal["saved", "recorded", "unavailable", "invalid"]
REPLY_FAILURES = {
    "draft_unavailable": "Try specifying Language: en or Language: pl, or edit the existing draft.",
    "source_unavailable": "The original could not be read as a supported plain-text email.",
    "generation_unverified": "The earlier model request could not be verified. Send a new draft request if needed.",
    "unsafe_reply_inputs": "Remove sensitive data or contact information from your instructions and facts.",
    "draft_changed": "The draft changed while the revision was being generated.",
}


def has_scope(row: ReplyScopeColumns, scope: Scope) -> bool:
    return (row.actor_id, row.chat_id, row.bot_id) == (
        scope.actor,
        scope.chat,
        scope.bot,
    )


async def receipt(session: AsyncSession, key: str) -> bool:
    statement = insert(ReceiptRow).values(delivery_key=key).on_conflict_do_nothing()
    return (
        await session.scalar(statement.returning(ReceiptRow.delivery_key)) is not None
    )


@dataclass(frozen=True)
class ReplyRequest:
    text: str
    operation_id: UUID | None = None
    draft_id: UUID | None = None


class PostgresReplyRequests(PostgresStore):
    def __init__(self, url: URL, *, notifications: bool = False) -> None:
        super().__init__(url)
        self._notifications = notifications

    async def policy_target(
        self, scope: Scope, alias: str, enable: bool
    ) -> tuple[UUID, int] | None:
        async with self._session() as session:
            row = (
                await session.execute(
                    select(
                        EmailAccountRow.id, EmailAccountRow.authorization_generation
                    ).where(EmailAccountRow.alias == alias)
                )
            ).one_or_none()
            if row is None:
                return None
            if (
                enable
                and await monitor_for_alias(
                    session, scope.actor, scope.chat, scope.bot, alias
                )
                is None
            ):
                return None
            if not enable:
                grant = await self._grant_for_account(session, scope, row.id)
                return (grant.id, grant.account_generation) if grant else None
            return row.id, row.authorization_generation

    @staticmethod
    async def _grant_for_account(
        session: AsyncSession, scope: Scope, account_id: UUID
    ) -> ReplyAIGrantRow | None:
        result = await session.scalars(
            select(ReplyAIGrantRow)
            .where(
                ReplyAIGrantRow.account_id == account_id,
                ReplyAIGrantRow.actor_id == scope.actor,
                ReplyAIGrantRow.chat_id == scope.chat,
                ReplyAIGrantRow.bot_id == scope.bot,
                ReplyAIGrantRow.revoked_at.is_(None),
            )
            .order_by(ReplyAIGrantRow.activated_at.desc())
            .limit(1)
        )
        return result.one_or_none()

    async def policy(
        self,
        scope: Scope,
        key: str,
        target: UUID,
        generation: int,
        alias: str,
        enable: bool,
    ) -> str:
        async with self._session.begin() as session:
            now = await database_now(session)
            if not enable:
                grant = await session.get(ReplyAIGrantRow, target)
                if (
                    grant is None
                    or not has_scope(grant, scope)
                    or grant.account_generation != generation
                ):
                    return NO_MATCH
                account = await lock_email_account(session, grant.account_id)
                await session.refresh(grant)
                if (
                    account is None
                    or account.alias != alias
                    or grant.revoked_at is not None
                ):
                    return NO_MATCH
                if not await receipt(session, key):
                    return NO_MATCH
                grant.revoked_at = now
                return "Mailbox AI reply authorization revoked."
            source = await self._discovery(session, scope, alias)
            if (
                source is None
                or source.account_id != target
                or source.account_generation != generation
                or await locked_source(session, source) is None
            ):
                return NO_MATCH
            if not await receipt(session, key):
                return NO_MATCH
            if await active_grant(session, source) is None:
                # Close older grants when the account's authorization generation changes.
                prior = await self._grant_for_account(session, scope, source.account_id)
                if prior is not None:
                    prior.revoked_at = now
                session.add(
                    ReplyAIGrantRow(
                        id=uuid4(),
                        actor_id=scope.actor,
                        chat_id=scope.chat,
                        bot_id=scope.bot,
                        account_id=target,
                        account_generation=generation,
                        mailbox="INBOX",
                        activated_at=now,
                    )
                )
            return "Mailbox AI reply authorization enabled."

    @staticmethod
    async def _discovery(
        session: AsyncSession, scope: Scope, alias: str
    ) -> ReplyOperationRow | None:
        grant = await monitor_for_alias(
            session, scope.actor, scope.chat, scope.bot, alias
        )
        if grant is None:
            return None
        return ReplyOperationRow(
            actor_id=scope.actor,
            chat_id=scope.chat,
            bot_id=scope.bot,
            account_id=grant.email_account_id,
            account_generation=grant.account_generation,
            mailbox="INBOX",
            task_id=grant.task_id,
            monitor_grant_id=grant.id,
        )

    async def enqueue(
        self,
        origin: Origin,
        kind: str,
        target: str | UUID,
        language: str | None = None,
        facts: tuple[str, ...] = (),
        instructions: str = "",
    ) -> str:
        return (
            await self.request(origin, kind, target, language, facts, instructions)
        ).text

    async def request(
        self,
        origin: Origin,
        kind: str,
        target: str | UUID,
        language: str | None = None,
        facts: tuple[str, ...] = (),
        instructions: str = "",
        *,
        expected_revision: int | None = None,
        locale: str = "en",
    ) -> ReplyRequest:
        scope, key = origin.scope, origin.delivery_key
        async with self._session.begin() as session:
            old = await session.scalar(
                select(ReplyOperationRow).where(ReplyOperationRow.receipt_key == key)
            )
            if old is not None:
                return (
                    ReplyRequest(f"Email reply request {old.id}", operation_id=old.id)
                    if has_scope(old, scope)
                    else ReplyRequest(NO_MATCH)
                )
            now = await database_now(session)
            source: ReplySourceColumns | None
            uidvalidity = uid = None
            grant_id = draft_id = None
            revision = None
            if kind == "discover":
                source = await self._discovery(session, scope, str(target))
            elif kind == "draft":
                ref = await session.get(ReplyReferenceRow, target)
                if ref is None or ref.expires_at <= now:
                    return ReplyRequest(NO_MATCH)
                source, uidvalidity, uid = ref, ref.uidvalidity, ref.uid
            else:
                draft = await session.get(ReplyDraftRow, target)
                if draft is None or draft.state != "open" or draft.expires_at <= now:
                    return ReplyRequest(NO_MATCH)
                source, uidvalidity, uid = draft, draft.uidvalidity, draft.uid
                grant_id, draft_id, revision = (
                    draft.reply_ai_grant_id,
                    draft.id,
                    draft.revision,
                )
            if (
                source is None
                or not has_scope(source, scope)
                or await locked_source(session, source, uidvalidity) is None
            ):
                return ReplyRequest(NO_MATCH)
            if kind != "discover":
                grant = await active_grant(session, source, grant_id)
                if grant is None:
                    return ReplyRequest(NO_MATCH)
                grant_id = grant.id
                if kind == "draft":
                    existing = await session.scalar(
                        select(ReplyDraftRow.id).where(
                            ReplyDraftRow.reply_ai_grant_id == grant_id,
                            ReplyDraftRow.uidvalidity == uidvalidity,
                            ReplyDraftRow.uid == uid,
                            ReplyDraftRow.state == "open",
                            ReplyDraftRow.expires_at > now,
                        )
                    )
                    if existing is not None:
                        return ReplyRequest(
                            f"Reply draft {existing} is already open.",
                            draft_id=existing,
                        )
                if draft_id is not None:
                    current = await session.get(
                        ReplyDraftRow,
                        draft_id,
                        populate_existing=True,
                        with_for_update=True,
                    )
                    if (
                        current is None
                        or current.state != "open"
                        or current.revision != revision
                        or (
                            expected_revision is not None
                            and current.revision != expected_revision
                        )
                        or current.expires_at <= now
                    ):
                        return ReplyRequest(NO_MATCH)
                pending = await session.scalar(
                    select(ReplyOperationRow.id).where(
                        ReplyOperationRow.account_id == source.account_id,
                        ReplyOperationRow.account_generation
                        == source.account_generation,
                        ReplyOperationRow.actor_id == scope.actor,
                        ReplyOperationRow.chat_id == scope.chat,
                        ReplyOperationRow.bot_id == scope.bot,
                        ReplyOperationRow.uidvalidity == uidvalidity,
                        ReplyOperationRow.uid == uid,
                        ReplyOperationRow.state.in_(("queued", "claimed")),
                    )
                )
                if pending is not None:
                    return ReplyRequest(
                        "A draft request for that message is already active.",
                        operation_id=pending,
                    )
            if not await receipt(session, key):
                old = await session.scalar(
                    select(ReplyOperationRow).where(
                        ReplyOperationRow.receipt_key == key
                    )
                )
                return (
                    ReplyRequest(f"Email reply request {old.id}", operation_id=old.id)
                    if old and has_scope(old, scope)
                    else ReplyRequest(NO_MATCH)
                )
            operation = ReplyOperationRow(
                **source_columns(source),
                id=uuid4(),
                receipt_key=key,
                kind=kind,
                state="queued",
                created_at=now,
                eligible_until=now + timedelta(minutes=5),
                reply_ai_grant_id=grant_id,
                uidvalidity=uidvalidity,
                uid=uid,
                draft_id=draft_id,
                draft_revision=revision,
            )
            session.add(operation)
            await session.flush()
            if kind != "discover":
                session.add(
                    ReplyOperationInputRow(
                        operation_id=operation.id,
                        language=language,
                        facts=list(facts),
                        instructions=instructions,
                    )
                )
            if self._notifications:
                enroll(session, scope, "reply_operation", operation.id, locale, now)
            return ReplyRequest(
                f"Email reply request {operation.id}", operation_id=operation.id
            )

    async def show_request(
        self, scope: Scope, request_id: UUID, discovery: bool
    ) -> str:
        async with self._session.begin() as session:
            row = await session.get(ReplyOperationRow, request_id)
            now = await database_now(session)
            if (
                row is None
                or not has_scope(row, scope)
                or (row.kind == "discover") != discovery
                or await locked_source(session, row, row.uidvalidity) is None
                or (
                    not discovery
                    and await active_grant(session, row, row.reply_ai_grant_id) is None
                )
            ):
                return NO_MATCH
            if row.state in {"queued", "claimed"} and row.eligible_until <= now:
                return "Email reply request expired."
            if row.state != "completed":
                reason = REPLY_FAILURES.get(
                    row.safe_reason or "", row.safe_reason or ""
                )
                return f"Email reply request: {row.state}. {reason}".rstrip()
            if not discovery:
                return f"Reply draft {row.draft_id}"
            refs = (
                await session.scalars(
                    select(ReplyReferenceRow)
                    .where(
                        ReplyReferenceRow.operation_id == row.id,
                        ReplyReferenceRow.expires_at > now,
                    )
                    .order_by(ReplyReferenceRow.uid.desc())
                )
            ).all()
            account = await session.scalar(
                select(EmailAccountRow.alias).where(
                    EmailAccountRow.id == row.account_id
                )
            )
            return (
                "\n".join(
                    f"{account} | {ref.received_at.isoformat()} | {ref.subject or '(no subject)'} | {ref.id}"
                    for ref in refs
                )
                or "No recent email references are available."
            )

    async def draft(
        self, scope: Scope, draft_id: UUID, *, expected_revision: int | None = None
    ) -> tuple[ReplyDraftRow, ReplyDraftPayloadRow | None, UUID | None] | None:
        async with self._session.begin() as session:
            draft = await session.get(ReplyDraftRow, draft_id)
            now = await database_now(session)
            if draft is None or not has_scope(draft, scope):
                return None
            if draft.state == "queued" and expected_revision is None:
                job = await session.scalar(
                    select(OutboundJobRow.id).where(
                        OutboundJobRow.reply_draft_id == draft.id
                    )
                )
                return draft, None, job
            if (
                draft.state != "open"
                or draft.expires_at <= now
                or await locked_source(session, draft, draft.uidvalidity) is None
                or await active_grant(session, draft, draft.reply_ai_grant_id) is None
            ):
                return None
            await session.refresh(draft, with_for_update=True)
            if (
                draft.state != "open"
                or draft.expires_at <= now
                or (
                    expected_revision is not None
                    and draft.revision != expected_revision
                )
            ):
                return None
            payload = await session.get(ReplyDraftPayloadRow, draft_id)
            return draft, payload, None

    async def save_feedback(
        self,
        scope: Scope,
        view_id: UUID,
        message_id: int,
        target: Target,
        action: str,
        *,
        token: str | None = None,
        comment: str | None = None,
        protected: tuple[str, ...] = (),
    ) -> FeedbackOutcome:
        reason = action if action in FEEDBACK_REASONS else None
        expected_kind = (
            "draft"
            if action == "feedback_positive"
            else "feedback_comment"
            if action == "feedback_comment"
            else "feedback_choices"
        )
        if (
            action
            not in (
                *FEEDBACK_REASONS,
                "feedback_positive",
                "feedback_skip",
                "feedback_comment",
            )
            or target.kind != expected_kind
            or target.revision is None
            or (comment is not None) != (action == "feedback_comment")
            or (token is None) != (action == "feedback_comment")
        ):
            return "unavailable"
        async with self._session.begin() as session:
            draft = await session.get(ReplyDraftRow, target.id)
            if (
                draft is None
                or not has_scope(draft, scope)
                or await locked_source(session, draft, draft.uidvalidity) is None
                or await active_grant(session, draft, draft.reply_ai_grant_id) is None
            ):
                return "unavailable"
            await session.refresh(draft, with_for_update=True)
            view = await session.get(ConversationViewRow, view_id, with_for_update=True)
            now = await database_now(session)
            if (
                draft.state != "open"
                or draft.revision != target.revision
                or draft.expires_at <= now
                or view is None
                or row_scope(view) != scope
                or view.message_id != message_id
                or view.expires_at <= now
                or target.fields() not in view.references
                or (
                    token is not None
                    and {"token": token, "action": action, "target": target.fields()}
                    not in view.actions
                )
            ):
                return "unavailable"
            payload = await session.get(ReplyDraftPayloadRow, draft.id)
            if payload is None:
                return "unavailable"
            if comment is not None:
                comment = comment.strip()
                if not safe_feedback_comment(comment, payload, protected):
                    return "invalid"
            inserted = await session.scalar(
                insert(DraftFeedbackRow)
                .values(
                    draft_id=draft.id,
                    draft_revision=draft.revision,
                    rating="positive" if action == "feedback_positive" else "negative",
                    reason=reason,
                    comment=comment,
                    created_at=now,
                )
                .on_conflict_do_nothing(
                    index_elements=[
                        DraftFeedbackRow.draft_id,
                        DraftFeedbackRow.draft_revision,
                    ]
                )
                .returning(DraftFeedbackRow.draft_id)
            )
            return "saved" if inserted is not None else "recorded"

    async def change(
        self,
        scope: Scope,
        key: str,
        draft_id: UUID,
        revision: int,
        body: str | None,
        *,
        require_authorization: bool = False,
        shorten: bool = False,
    ) -> str:
        async with self._session.begin() as session:
            draft = await session.get(ReplyDraftRow, draft_id)
            if draft is None or not has_scope(draft, scope):
                return NO_MATCH
            if (body is not None or require_authorization or shorten) and (
                await locked_source(session, draft, draft.uidvalidity) is None
                or await active_grant(session, draft, draft.reply_ai_grant_id) is None
            ):
                return NO_MATCH
            await session.refresh(draft, with_for_update=True)
            now = await database_now(session)
            if (
                draft.state != "open"
                or draft.expires_at <= now
                or draft.revision != revision
            ):
                return NO_MATCH
            payload = await session.get(ReplyDraftPayloadRow, draft_id)
            if payload is None:
                return NO_MATCH
            if shorten:
                body = shorten_draft(payload.body, payload.courtesy_spans)
                if body is None:
                    return "shortening_unavailable"
            if not await receipt(session, key):
                return NO_MATCH
            await clear_feedback_comment(session, draft.id, draft.revision)
            draft.updated_at = now
            if body is None:
                draft.state = "discarded"
                await session.execute(
                    delete(ReplyDraftPayloadRow).where(
                        ReplyDraftPayloadRow.draft_id == draft_id
                    )
                )
                return "Reply draft discarded."
            payload.body = body
            payload.courtesy_spans = None
            draft.revision += 1
            draft.expires_at = now + timedelta(days=7)
            return f"Reply draft {draft.id} updated to revision {draft.revision}."

    async def discard_revision(self, scope: Scope, draft_id: UUID) -> int | None:
        async with self._session() as session:
            now = await database_now(session)
            return (
                await session.scalars(
                    select(ReplyDraftRow.revision).where(
                        ReplyDraftRow.id == draft_id,
                        ReplyDraftRow.actor_id == scope.actor,
                        ReplyDraftRow.chat_id == scope.chat,
                        ReplyDraftRow.bot_id == scope.bot,
                        ReplyDraftRow.state == "open",
                        ReplyDraftRow.expires_at > now,
                    )
                )
            ).one_or_none()


def safe_feedback_comment(
    comment: str, payload: ReplyDraftPayloadRow, protected: tuple[str, ...]
) -> bool:
    if (
        not 1 <= len(comment) <= FEEDBACK_COMMENT_LIMIT
        or not safe_content(comment, multiline=True)
        or _PRIVATE_COMMENT.search(comment)
        or any(secret and secret in comment for secret in protected)
    ):
        return False
    normalized = " ".join(comment.casefold().split())
    return all(
        not text or " ".join(text.casefold().split()) not in normalized
        for text in (payload.body, payload.subject)
        if text and text.strip()
    )


def shorten_draft(body: str, spans: list[int] | None) -> str | None:
    if spans is None or len(spans) not in {2, 4}:
        return None
    parts: list[str] = []
    offset = 0
    for start, end in zip(spans[::2], spans[1::2], strict=True):
        if not offset <= start < end <= len(body):
            return None
        parts.append(body[offset:start])
        offset = end
    parts.append(body[offset:])
    shortened = "".join(parts).strip("\n")
    return shortened if shortened.strip() and len(shortened) < len(body) else None
