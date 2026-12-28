"""Owner-scoped structured rating queries for prompt improvement."""

from uuid import UUID

from sqlalchemy import and_, func, or_, select, tuple_

from eshopi_agent.persistence.email.reply_authorization import (
    active_grant,
    locked_source,
)
from eshopi_agent.persistence.email.reply_models import (
    DraftFeedbackRow,
    ReplyDraftRow,
    ReplyOperationRow,
)
from eshopi_agent.persistence.prompts.versions import PromptStore, require_owner
from eshopi_agent.shared.email_reply import FEEDBACK_REASONS

FEEDBACK_LIMIT = 100

type NegativeRatings = dict[tuple[UUID, int], str]


async def load_authorized_negative_ratings(
    store: PromptStore,
    reply_grant_id: UUID,
    baseline_prompt_id: int,
    rating_keys: tuple[tuple[UUID, int], ...] | None = None,
) -> NegativeRatings:
    """Load structured ratings and recheck the original grants under source locks."""
    # An operation that reused a draft did not produce that revision.
    producer_query = (
        select(
            DraftFeedbackRow.draft_id,
            DraftFeedbackRow.draft_revision,
            DraftFeedbackRow.reason,
            DraftFeedbackRow.created_at,
            ReplyOperationRow.prompt_version_id.label("prompt_version_id"),
            func.count()
            .over(
                partition_by=(
                    DraftFeedbackRow.draft_id,
                    DraftFeedbackRow.draft_revision,
                )
            )
            .label("producers"),
        )
        .join(ReplyDraftRow, ReplyDraftRow.id == DraftFeedbackRow.draft_id)
        .join(
            ReplyOperationRow,
            and_(
                ReplyOperationRow.draft_id == DraftFeedbackRow.draft_id,
                ReplyOperationRow.result_draft_revision
                == DraftFeedbackRow.draft_revision,
                ReplyOperationRow.reply_ai_grant_id == reply_grant_id,
                ReplyOperationRow.task_id == ReplyDraftRow.task_id,
                ReplyOperationRow.monitor_grant_id == ReplyDraftRow.monitor_grant_id,
                ReplyOperationRow.actor_id == ReplyDraftRow.actor_id,
                ReplyOperationRow.chat_id == ReplyDraftRow.chat_id,
                ReplyOperationRow.bot_id == ReplyDraftRow.bot_id,
                ReplyOperationRow.account_id == ReplyDraftRow.account_id,
                ReplyOperationRow.account_generation
                == ReplyDraftRow.account_generation,
                ReplyOperationRow.mailbox == ReplyDraftRow.mailbox,
                ReplyOperationRow.uidvalidity == ReplyDraftRow.uidvalidity,
                ReplyOperationRow.uid == ReplyDraftRow.uid,
                ReplyOperationRow.state == "completed",
                ReplyOperationRow.model_dispatched_at.is_not(None),
                ReplyOperationRow.settled_at <= DraftFeedbackRow.created_at,
                or_(
                    and_(
                        ReplyOperationRow.kind == "draft",
                        DraftFeedbackRow.draft_revision == 1,
                        ReplyOperationRow.settled_at == ReplyDraftRow.created_at,
                    ),
                    and_(
                        ReplyOperationRow.kind == "regenerate",
                        ReplyOperationRow.draft_revision + 1
                        == DraftFeedbackRow.draft_revision,
                    ),
                ),
            ),
        )
        .where(
            DraftFeedbackRow.rating == "negative",
            ReplyDraftRow.reply_ai_grant_id == reply_grant_id,
        )
    )
    if rating_keys is not None:
        if not rating_keys:
            return {}
        producer_query = producer_query.where(
            tuple_(DraftFeedbackRow.draft_id, DraftFeedbackRow.draft_revision).in_(
                rating_keys
            )
        )
    producer_candidates = producer_query.subquery()
    statement = (
        select(
            producer_candidates.c.draft_id,
            producer_candidates.c.draft_revision,
            producer_candidates.c.reason,
        )
        .where(
            producer_candidates.c.producers == 1,
            producer_candidates.c.prompt_version_id == baseline_prompt_id,
        )
        .order_by(
            producer_candidates.c.created_at.desc(),
            producer_candidates.c.draft_id,
            producer_candidates.c.draft_revision,
        )
        .limit(FEEDBACK_LIMIT)
    )
    authorized_ratings: NegativeRatings = {}
    async with store._session.begin() as session:
        await require_owner(session)
        rating_rows = (await session.execute(statement)).all()
    # Lock one mailbox task per transaction and release all locks before provider work.
    for draft_id, draft_revision, reason in rating_rows:
        async with store._session.begin() as session:
            await require_owner(session)
            draft = await session.get(ReplyDraftRow, draft_id)
            if (
                draft is not None
                and draft.reply_ai_grant_id == reply_grant_id
                and await locked_source(session, draft, draft.uidvalidity) is not None
                and await active_grant(session, draft, reply_grant_id) is not None
            ):
                current_rating = (
                    await session.execute(
                        select(DraftFeedbackRow.reason).where(
                            DraftFeedbackRow.draft_id == draft_id,
                            DraftFeedbackRow.draft_revision == draft_revision,
                            DraftFeedbackRow.rating == "negative",
                        )
                    )
                ).one_or_none()
                if current_rating is not None and current_rating[0] == reason:
                    authorized_ratings[draft_id, draft_revision] = (
                        reason if reason in FEEDBACK_REASONS else "unknown"
                    )
    return authorized_ratings
