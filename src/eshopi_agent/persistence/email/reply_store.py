"""Bot-role transactions for reply requests, feedback, and draft changes."""

from collections.abc import Sequence
from typing import Literal
from uuid import UUID

from sqlalchemy.engine import URL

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
    QueuedReplyRequest,
    ReplyDeliveryStatus,
    ReplyRequestStatus,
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
from eshopi_agent.shared.conversation_views import Scope, Target
from eshopi_agent.shared.email_reply import (
    FEEDBACK_REASONS,
    safe_feedback_comment,
)
from eshopi_agent.shared.reply_rendering import shorten_draft

type FeedbackOutcome = Literal["saved", "recorded", "unavailable", "invalid"]
type DraftChange = int | Literal["discarded", "shortening_unavailable"] | None


class PostgresReplyRequests(PostgresStore):
    def __init__(self, url: URL, *, notifications: bool = False) -> None:
        super().__init__(url)
        self._notifications = notifications

    async def policy_target(
        self, scope: Scope, alias: str, enable: bool
    ) -> tuple[UUID, int] | None:
        async with self._session() as session:
            return await find_reply_policy_target(session, scope, alias, enable)

    async def apply_policy(
        self,
        scope: Scope,
        key: str,
        target: UUID,
        generation: int,
        alias: str,
        enable: bool,
    ) -> bool:
        async with self._session.begin() as session:
            return await apply_reply_policy(
                session, scope, key, target, generation, alias, enable
            )

    async def queue_request(
        self,
        scope: Scope,
        delivery_key: str,
        kind: str,
        target: str | UUID,
        language: str | None = None,
        facts: tuple[str, ...] = (),
        instructions: str = "",
        *,
        expected_revision: int | None = None,
        locale: str = "en",
    ) -> QueuedReplyRequest | None:
        async with self._session.begin() as session:
            return await queue_reply_request(
                session,
                scope,
                delivery_key,
                kind,
                target,
                language,
                facts,
                instructions,
                expected_revision=expected_revision,
                locale=locale,
                notifications=self._notifications,
            )

    async def read_request_status(
        self, scope: Scope, request_id: UUID, discovery: bool
    ) -> ReplyRequestStatus | None:
        async with self._session.begin() as session:
            return await read_reply_request_status(
                session, scope, request_id, discovery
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
                if not safe_feedback_comment(
                    comment, payload.body, payload.subject, protected
                ):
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

    async def change_draft(
        self,
        scope: Scope,
        key: str,
        draft_id: UUID,
        revision: int,
        body: str | None,
        *,
        require_authorization: bool = False,
        shorten: bool = False,
    ) -> DraftChange:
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
                return None
            draft, payload, now = locked_draft
            if shorten:
                body = shorten_draft(payload.body, payload.courtesy_spans)
                if body is None:
                    return "shortening_unavailable"
            if not await apply_locked_draft_change(
                session, key, draft, payload, body, now
            ):
                return None
            if body is None:
                return "discarded"
            return draft.revision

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
