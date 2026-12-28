"""Bot workflows for reply requests, feedback, and draft changes."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy.engine import URL

from eshopi_agent.bot.task_confirmation import Origin
from eshopi_agent.bot.tools import Scope
from eshopi_agent.persistence.conversation.context import scope_key
from eshopi_agent.persistence.database import PostgresStore
from eshopi_agent.persistence.email.draft_feedback import (
    insert_draft_feedback,
    load_locked_feedback_payload,
)
from eshopi_agent.persistence.email.reply_models import (
    ReplyDraftPayloadRow,
    ReplyDraftRow,
)
from eshopi_agent.persistence.email.reply_requests import (
    ReplyDeliveryStatus,
    apply_locked_draft_change,
    apply_reply_policy,
    find_discardable_revision,
    find_reply_policy_target,
    list_open_draft_candidates,
    load_draft_delivery_status,
    load_reply_draft,
    lock_reply_draft_for_change,
    queue_reply_request,
    read_reply_request_status,
    resolve_result_draft_revision,
)
from eshopi_agent.shared.conversation_views import Target
from eshopi_agent.shared.email_reply import (
    FEEDBACK_COMMENT_LIMIT,
    FEEDBACK_REASONS,
)
from eshopi_agent.shared.outbound_email import safe_content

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
            return await find_reply_policy_target(session, scope, alias, enable)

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
            changed = await apply_reply_policy(
                session, scope, key, target, generation, alias, enable
            )
        if not changed:
            return NO_MATCH
        if enable:
            return "Mailbox AI reply authorization enabled."
        return "Mailbox AI reply authorization revoked."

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
        async with self._session.begin() as session:
            queued = await queue_reply_request(
                session,
                origin.scope,
                origin.delivery_key,
                kind,
                target,
                language,
                facts,
                instructions,
                expected_revision=expected_revision,
                locale=locale,
                notifications=self._notifications,
            )
        if queued is None:
            return ReplyRequest(NO_MATCH)
        if queued.kind == "open_draft":
            return ReplyRequest(
                f"Reply draft {queued.id} is already open.", draft_id=queued.id
            )
        if queued.kind == "pending":
            return ReplyRequest(
                "A draft request for that message is already active.",
                operation_id=queued.id,
            )
        return ReplyRequest(f"Email reply request {queued.id}", operation_id=queued.id)

    async def show_request(
        self, scope: Scope, request_id: UUID, discovery: bool
    ) -> str:
        async with self._session.begin() as session:
            status = await read_reply_request_status(
                session, scope, request_id, discovery
            )
        if status is None:
            return NO_MATCH
        if status.expired_before_processing:
            return "Email reply request expired."
        if status.state != "completed":
            reason = REPLY_FAILURES.get(
                status.safe_reason or "", status.safe_reason or ""
            )
            return f"Email reply request: {status.state}. {reason}".rstrip()
        if not discovery:
            return f"Reply draft {status.draft_id}"
        return (
            "\n".join(
                f"{status.account_alias} | {ref.received_at.isoformat()} | {ref.subject or '(no subject)'} | {ref.id}"
                for ref in status.references
            )
            or "No recent email references are available."
        )

    async def draft(
        self, scope: Scope, draft_id: UUID, *, expected_revision: int | None = None
    ) -> tuple[ReplyDraftRow, ReplyDraftPayloadRow | None, UUID | None] | None:
        async with self._session.begin() as session:
            return await load_reply_draft(
                session, scope, draft_id, expected_revision=expected_revision
            )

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
        draft_revision = target.revision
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
            or draft_revision is None
            or (comment is not None) != (action == "feedback_comment")
            or (token is None) != (action == "feedback_comment")
        ):
            return "unavailable"

        target_fields = target.fields()
        bound_action: dict[str, object] | None = (
            {"token": token, "action": action, "target": target_fields}
            if token is not None
            else None
        )
        async with self._session.begin() as session:
            locked_feedback = await load_locked_feedback_payload(
                session,
                scope_ids=scope_key(scope),
                draft_id=target.id,
                draft_revision=draft_revision,
                view_id=view_id,
                message_id=message_id,
                target_fields=target_fields,
                bound_action=bound_action,
            )
            if locked_feedback is None:
                return "unavailable"
            payload, checked_at = locked_feedback
            if comment is not None:
                comment = comment.strip()
                if not safe_feedback_comment(comment, payload, protected):
                    return "invalid"
            inserted = await insert_draft_feedback(
                session,
                draft_id=target.id,
                draft_revision=draft_revision,
                rating="positive" if action == "feedback_positive" else "negative",
                reason=reason,
                comment=comment,
                created_at=checked_at,
            )
            return "saved" if inserted else "recorded"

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
            locked_draft = await lock_reply_draft_for_change(
                session,
                scope,
                draft_id,
                revision,
                require_authorization=body is not None
                or require_authorization
                or shorten,
            )
            if locked_draft is None:
                return NO_MATCH
            draft, payload, now = locked_draft
            if shorten:
                body = shorten_draft(payload.body, payload.courtesy_spans)
                if body is None:
                    return "shortening_unavailable"
            if not await apply_locked_draft_change(
                session, key, draft, payload, body, now
            ):
                return NO_MATCH
            if body is None:
                return "Reply draft discarded."
            return f"Reply draft {draft.id} updated to revision {draft.revision}."

    async def discard_revision(self, scope: Scope, draft_id: UUID) -> int | None:
        async with self._session() as session:
            return await find_discardable_revision(session, scope, draft_id)

    async def resolve_result_draft(
        self, scope: Scope, operation_id: UUID
    ) -> Target | None:
        async with self._session() as session:
            resolved = await resolve_result_draft_revision(session, scope, operation_id)
        return Target("draft", *resolved) if resolved is not None else None

    async def open_draft_candidates(
        self, scope: Scope, alias: str | None, focus: Target | None
    ) -> tuple[bool, Sequence[tuple[UUID, int, UUID]]]:
        async with self._session() as session:
            return await list_open_draft_candidates(
                session,
                scope,
                alias,
                focus.kind if focus is not None else None,
                focus.id if focus is not None else None,
            )

    async def delivery_status(
        self, scope: Scope, draft_id: UUID, draft_revision: int
    ) -> ReplyDeliveryStatus | None:
        async with self._session.begin() as session:
            return await load_draft_delivery_status(
                session, scope, draft_id, draft_revision
            )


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
