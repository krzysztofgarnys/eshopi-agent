import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from eshopi_agent.bot.tools import Scope
from eshopi_agent.integrations.imap import RecentMessage
from eshopi_agent.persistence.conversation.context import PostgresConversationContext
from eshopi_agent.persistence.conversation.models import ConversationViewRow
from eshopi_agent.persistence.email.reply_execution import PostgresReplyWorker
from eshopi_agent.persistence.email.reply_models import (
    DraftFeedbackRow,
    ReplyDraftRow,
    ReplyOperationRow,
    ReplyReferenceRow,
)
from eshopi_agent.persistence.email.reply_store import PostgresReplyRequests
from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.shared.conversation_views import Target, View
from eshopi_agent.shared.tasks import Definition, Frequency, ReminderScope, Schedule
from tests.fixtures.credential_store import restricted_roles, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.fixtures.outbound_email import configured_queue
from tests.test_scheduled_repository import run

SCOPE = Scope(100, 101, 102)


@pytest.mark.postgres
def test_feedback_is_revision_bound_idempotent_and_scrubbed() -> None:
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):

        async def scenario() -> None:
            async with (
                configured_queue(url, roles["credential_operator"], roles["bot"]) as (
                    _,
                    email,
                    _,
                ),
                scoped_store(PostgresTaskStore(url), url, roles["bot"]) as tasks,
                scoped_store(PostgresReplyRequests(url), url, roles["bot"]) as requests,
                scoped_store(
                    PostgresReplyRequests(url), url, roles["bot"]
                ) as restarted,
                scoped_store(
                    PostgresConversationContext(url), url, roles["bot"]
                ) as context,
                scoped_store(PostgresReplyWorker(url), url, roles["worker"]) as worker,
            ):
                alias = email.sender.alias
                account = await tasks.email_account(alias)
                assert account is not None
                await tasks.create(
                    SCOPE.actor,
                    "feedback-monitor",
                    Definition(
                        "Outbox monitor", "", Schedule(Frequency.INTERVAL, 1), account
                    ),
                    scope=ReminderScope(SCOPE.actor, SCOPE.bot, SCOPE.chat, account),
                )
                policy = await requests.policy_target(SCOPE, alias, True)
                assert policy is not None
                await requests.apply_policy(
                    SCOPE, "feedback-policy", *policy, alias, True
                )

                await requests.queue_request(SCOPE, uuid4().hex, "discover", alias)
                lookup = await worker.claim_next_operation(SCOPE.actor, SCOPE.bot)
                assert lookup is not None
                await worker.publish_recent_references(
                    lookup, 7, [RecentMessage(42, datetime.now(UTC), "Question")]
                )
                async with requests._session() as session:
                    reference = await session.scalar(select(ReplyReferenceRow.id))
                    assert reference is not None

                async def new_draft() -> UUID:
                    request = await requests.queue_request(
                        SCOPE, uuid4().hex, "draft", reference
                    )
                    work = await worker.claim_next_operation(SCOPE.actor, SCOPE.bot)
                    assert (
                        request is not None
                        and work is not None
                        and work.id == request.id
                    )
                    assert await worker.record_model_dispatch(work) is not None
                    await worker.publish_generated_draft(
                        work, "Thank you for your message.", None
                    )
                    async with worker._session() as session:
                        draft_id = await session.scalar(
                            select(ReplyOperationRow.draft_id).where(
                                ReplyOperationRow.id == work.id
                            )
                        )
                        assert draft_id is not None
                        return draft_id

                async def prompt(
                    draft_id: UUID, message_id: int
                ) -> tuple[UUID, Target]:
                    target = Target("feedback_comment", draft_id, 1)
                    view = await context.prepare(
                        SCOPE, View("Fixture prompt", (target,)), "en"
                    )
                    assert view.view_id is not None
                    await context.bind(view.view_id, SCOPE, message_id)
                    return view.view_id, target

                first = await new_draft()
                view, target = await prompt(first, 111)
                for other in (
                    Scope(99, 101, 102),
                    Scope(100, 99, 102),
                    Scope(100, 101, 99),
                ):
                    assert (
                        await requests.save_feedback(
                            other,
                            view,
                            111,
                            target,
                            "feedback_comment",
                            comment="Needs more context.",
                        )
                        == "unavailable"
                    )
                assert (
                    await requests.save_feedback(
                        SCOPE,
                        view,
                        112,
                        target,
                        "feedback_comment",
                        comment="Needs more context.",
                    )
                    == "unavailable"
                )
                assert (
                    await requests.save_feedback(
                        SCOPE,
                        view,
                        111,
                        target,
                        "feedback_comment",
                        comment="Thank you for your message.",
                    )
                    == "invalid"
                )
                assert (
                    await requests.save_feedback(
                        SCOPE, view, 111, target, "feedback_comment", comment="x" * 401
                    )
                    == "invalid"
                )
                ratings = await asyncio.gather(
                    requests.save_feedback(
                        SCOPE,
                        view,
                        111,
                        target,
                        "feedback_comment",
                        comment="Needs more context.",
                    ),
                    restarted.save_feedback(
                        SCOPE,
                        view,
                        111,
                        target,
                        "feedback_comment",
                        comment="The tone is too formal.",
                    ),
                )
                assert sorted(ratings) == ["recorded", "saved"]
                stored = connection.execute(
                    select(DraftFeedbackRow.comment).where(
                        DraftFeedbackRow.draft_id == first
                    )
                ).scalar_one()
                assert stored in {"Needs more context.", "The tone is too formal."}
                with pytest.raises(IntegrityError), connection.begin_nested():
                    connection.execute(
                        insert(DraftFeedbackRow).values(
                            draft_id=first,
                            draft_revision=2,
                            rating="positive",
                            reason="factual_issue",
                            created_at=datetime.now(UTC),
                        )
                    )

                def expire(draft_id: UUID) -> None:
                    connection.execute(
                        update(ReplyDraftRow)
                        .where(ReplyDraftRow.id == draft_id)
                        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
                    )
                    connection.commit()

                expire(first)
                replacement = await new_draft()
                assert first != replacement
                assert connection.execute(
                    select(DraftFeedbackRow.rating, DraftFeedbackRow.comment).where(
                        DraftFeedbackRow.draft_id == first
                    )
                ).one() == ("negative", None)
                second_view, second_target = await prompt(replacement, 112)
                assert (
                    await requests.save_feedback(
                        SCOPE,
                        second_view,
                        112,
                        second_target,
                        "feedback_comment",
                        comment="Needs more context.",
                    )
                    == "saved"
                )
                expired_binding, expired_target = await prompt(replacement, 113)
                connection.execute(
                    update(ConversationViewRow)
                    .where(ConversationViewRow.id == expired_binding)
                    .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
                )
                connection.commit()
                assert (
                    await requests.save_feedback(
                        SCOPE,
                        expired_binding,
                        113,
                        expired_target,
                        "feedback_comment",
                        comment="Needs more context.",
                    )
                    == "unavailable"
                )
                policy = await requests.policy_target(SCOPE, alias, False)
                assert policy is not None
                await requests.apply_policy(
                    SCOPE, "feedback-revoke", *policy, alias, False
                )
                assert (
                    await requests.save_feedback(
                        SCOPE,
                        second_view,
                        112,
                        second_target,
                        "feedback_comment",
                        comment="Needs more context.",
                    )
                    == "unavailable"
                )
                expire(replacement)
                await worker.expire_reply_data()
                assert connection.execute(
                    select(DraftFeedbackRow.rating, DraftFeedbackRow.comment).where(
                        DraftFeedbackRow.draft_id == replacement
                    )
                ).one() == ("negative", None)

        run(scenario())
