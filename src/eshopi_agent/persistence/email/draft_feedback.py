"""Lock, insert, and purge draft feedback within the calling transaction."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.persistence.conversation.context import lock_conversation_view
from eshopi_agent.persistence.database import database_now
from eshopi_agent.persistence.email.reply_authorization import (
    active_grant,
    locked_source,
)
from eshopi_agent.persistence.email.reply_models import (
    DraftFeedbackRow,
    ReplyDraftPayloadRow,
    ReplyDraftRow,
)


async def load_locked_feedback_payload(
    session: AsyncSession,
    *,
    scope_ids: tuple[int, int, int],
    draft_id: UUID,
    draft_revision: int,
    view_id: UUID,
    message_id: int,
    target_fields: dict[str, object],
    bound_action: dict[str, object] | None,
) -> tuple[ReplyDraftPayloadRow, datetime] | None:
    """Check original grants, then lock and verify the exact draft and saved view."""
    draft = await session.get(ReplyDraftRow, draft_id)
    if (
        draft is None
        or (draft.actor_id, draft.chat_id, draft.bot_id) != scope_ids
        or await locked_source(session, draft, draft.uidvalidity) is None
        or await active_grant(session, draft, draft.reply_ai_grant_id) is None
    ):
        return None

    await session.refresh(draft, with_for_update=True)
    view = await lock_conversation_view(session, view_id)
    checked_at = await database_now(session)
    if (
        draft.state != "open"
        or draft.revision != draft_revision
        or draft.expires_at <= checked_at
        or view is None
        or (view.actor_id, view.chat_id, view.bot_id) != scope_ids
        or view.message_id != message_id
        or view.expires_at <= checked_at
        or target_fields not in view.references
        or (bound_action is not None and bound_action not in view.actions)
    ):
        return None

    payload = await session.get(ReplyDraftPayloadRow, draft.id)
    if payload is None:
        return None
    return payload, checked_at


async def insert_draft_feedback(
    session: AsyncSession,
    *,
    draft_id: UUID,
    draft_revision: int,
    rating: Literal["positive", "negative"],
    reason: str | None,
    comment: str | None,
    created_at: datetime,
) -> bool:
    """Insert one rating for the locked draft revision. Return false on conflict."""
    inserted = await session.scalar(
        insert(DraftFeedbackRow)
        .values(
            draft_id=draft_id,
            draft_revision=draft_revision,
            rating=rating,
            reason=reason,
            comment=comment,
            created_at=created_at,
        )
        .on_conflict_do_nothing(
            index_elements=[
                DraftFeedbackRow.draft_id,
                DraftFeedbackRow.draft_revision,
            ]
        )
        .returning(DraftFeedbackRow.draft_id)
    )
    return inserted is not None


async def clear_feedback_comment(
    session: AsyncSession, draft_id: UUID, draft_revision: int
) -> None:
    await session.execute(
        update(DraftFeedbackRow)
        .where(
            DraftFeedbackRow.draft_id == draft_id,
            DraftFeedbackRow.draft_revision == draft_revision,
        )
        .values(comment=None)
        .execution_options(synchronize_session=False)
    )
