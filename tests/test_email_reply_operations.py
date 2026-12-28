import asyncio
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update

from eshopi_agent.bot.email_reply_commands import ReplyCommands
from eshopi_agent.bot.reply_messages import (
    NO_MATCH,
    render_reply_request,
    render_reply_request_status,
)
from eshopi_agent.bot.task_confirmation import Origin, PreviewReply
from eshopi_agent.bot.task_management import BAD_CONFIRMATION, TaskManagement
from eshopi_agent.bot.tools import Scope
from eshopi_agent.integrations.imap import RecentMessage, reply_envelope
from eshopi_agent.integrations.openai_reply import INSTRUCTIONS
from eshopi_agent.integrations.smtp import mime_message
from eshopi_agent.persistence.conversation.context import PostgresConversationContext
from eshopi_agent.persistence.email.outbound_execution import PostgresOutboundWorker
from eshopi_agent.persistence.email.outbound_models import (
    OutboundAttemptRow,
    OutboundJobRow,
)
from eshopi_agent.persistence.email.reply_execution import PostgresReplyWorker
from eshopi_agent.persistence.email.reply_models import (
    DraftFeedbackRow,
    ReplyDraftPayloadRow,
    ReplyDraftRow,
    ReplyOperationInputRow,
    ReplyOperationRow,
)
from eshopi_agent.persistence.email.reply_store import PostgresReplyRequests
from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.shared.conversation_views import Target, View
from eshopi_agent.shared.email_execution import ModelObservation
from eshopi_agent.shared.outbound_email import EmailState
from eshopi_agent.shared.tasks import (
    Definition,
    Frequency,
    OutcomeKind,
    ReminderScope,
    Schedule,
)
from tests.fixtures.credential_store import restricted_roles, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.fixtures.outbound_email import configured_queue
from tests.test_scheduled_repository import run

SCOPE = Scope(100, 101, 102)


@pytest.mark.postgres
def test_user_requested_reply_lifecycle_and_revocation() -> None:
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):

        def conn_feedback(draft_id: UUID, revision: int) -> tuple[str, str | None]:
            return (
                connection.execute(
                    select(DraftFeedbackRow.rating, DraftFeedbackRow.comment).where(
                        DraftFeedbackRow.draft_id == draft_id,
                        DraftFeedbackRow.draft_revision == revision,
                    )
                )
                .tuples()
                .one()
            )

        async def scenario() -> None:
            async with (
                configured_queue(url, roles["credential_operator"], roles["bot"]) as (
                    queue,
                    email,
                    cipher,
                ),
                scoped_store(PostgresTaskStore(url), url, roles["bot"]) as task_store,
                scoped_store(PostgresReplyRequests(url), url, roles["bot"]) as requests,
                scoped_store(PostgresReplyWorker(url), url, roles["worker"]) as worker,
                scoped_store(
                    PostgresConversationContext(url), url, roles["bot"]
                ) as context,
                scoped_store(
                    PostgresOutboundWorker(url), url, roles["worker"]
                ) as delivery,
            ):
                clock = int(datetime.now(UTC).timestamp())
                bot = TaskManagement(
                    SCOPE.actor,
                    SCOPE.bot,
                    None,
                    task_store,
                    (),
                    clock=lambda: clock,
                    outbound=queue,
                    replies=ReplyCommands(requests, queue),
                )
                account = await task_store.email_account(email.sender.alias)
                assert account is not None
                monitor = await task_store.create(
                    SCOPE.actor,
                    "reply-monitor",
                    Definition(
                        "Outbox monitor", "", Schedule(Frequency.INTERVAL, 1), account
                    ),
                    scope=ReminderScope(SCOPE.actor, SCOPE.bot, SCOPE.chat, account),
                )
                assert monitor.kind == OutcomeKind.CREATED
                message = 0

                async def ask(text: str) -> str:
                    nonlocal message
                    message += 1
                    origin = Origin(SCOPE, f"telegram:102:101:{message}", clock)
                    return (await bot.propose(origin, text, message)).text

                async def confirm(preview: str) -> str:
                    return (
                        await bot.confirm(
                            SCOPE, PreviewReply(preview, SCOPE.bot, SCOPE.chat), message
                        )
                    ).text

                discovery = UUID((await ask("List recent email in outbox")).split()[-1])
                lookup = await worker.claim_next_operation(SCOPE.actor, SCOPE.bot)
                assert lookup is not None and lookup.id == discovery
                assert await worker.authorize_source_read(lookup, cipher) is not None
                await worker.publish_recent_references(
                    lookup, 7, [RecentMessage(42, datetime.now(UTC), "Question")]
                )
                reference = UUID(
                    (await ask(f"Show recent email {discovery}")).split()[-1]
                )
                assert (
                    render_reply_request_status(
                        await requests.read_request_status(
                            Scope(99, 101, 102), discovery, True
                        ),
                        True,
                    )
                    == NO_MATCH
                )
                assert await ask(f"Draft a reply to {reference}") == NO_MATCH
                assert (
                    await confirm(await ask("Enable AI reply drafting for outbox"))
                    == "Mailbox AI reply authorization enabled."
                )
                request = UUID((await ask(f"Draft a reply to {reference}")).split()[-1])
                first, second = await asyncio.gather(
                    worker.claim_next_operation(SCOPE.actor, SCOPE.bot),
                    worker.claim_next_operation(SCOPE.actor, SCOPE.bot),
                )
                claim = first or second
                assert (
                    claim is not None
                    and claim.id == request
                    and (first is None or second is None)
                )
                assert await worker.authorize_source_read(claim, cipher) is not None
                dispatch = await worker.record_model_dispatch(claim)
                assert dispatch is not None and dispatch.prompt == INSTRUCTIONS
                async with worker._session() as session:
                    operation = await session.get(ReplyOperationRow, request)
                    assert (
                        operation is not None
                        and operation.prompt_version_id is not None
                    )
                assert await worker.record_model_dispatch(claim) is None
                envelope = reply_envelope(
                    b"From: buyer@example.test\r\nMessage-ID: <parent@example.test>\r\n\r\n",
                    "Question",
                )
                assert envelope is not None
                await worker.publish_generated_draft(
                    claim, "Thank you for your message.", envelope
                )
                draft = UUID((await ask(f"Show reply request {request}")).split()[-1])
                bot = TaskManagement(
                    SCOPE.actor,
                    SCOPE.bot,
                    None,
                    task_store,
                    (),
                    clock=lambda: clock,
                    outbound=queue,
                    replies=ReplyCommands(requests, queue),
                )

                async def add_comment(
                    draft_id: UUID, revision: int, anchor: int
                ) -> None:
                    target = Target("feedback_comment", draft_id, revision)
                    view = await context.prepare(
                        SCOPE, View("Fixture prompt", (target,)), "en"
                    )
                    assert view.view_id is not None
                    await context.bind(view.view_id, SCOPE, anchor)
                    assert (
                        await requests.save_feedback(
                            SCOPE,
                            view.view_id,
                            anchor,
                            target,
                            "feedback_comment",
                            comment="Please make this clearer.",
                        )
                        == "saved"
                    )

                await add_comment(draft, 1, 2001)
                assert "Thank you" in await ask(f"Show reply draft {draft}")
                preview = await ask(f"Send reply draft {draft}")
                assert "/confirm" in preview
                assert await delivery.claim(SCOPE.actor, SCOPE.bot) is None
                assert "revision 2" in await ask(
                    f"Edit reply draft {draft}\nBody:\nCould you share your order number?"
                )
                assert await confirm(preview) == NO_MATCH
                assert conn_feedback(draft, 1) == ("negative", None)
                await add_comment(draft, 2, 2002)
                regen = UUID((await ask(f"Regenerate reply draft {draft}")).split()[-1])
                regen_claim = await worker.claim_next_operation(SCOPE.actor, SCOPE.bot)
                assert regen_claim and regen_claim.id == regen
                assert await worker.record_model_dispatch(regen_claim) is not None
                await worker.record_failure(
                    regen_claim,
                    "draft_unavailable",
                    ModelObservation("reported-model", 41),
                )
                async with worker._session() as session:
                    revision = await session.get(ReplyOperationRow, regen)
                    assert revision is not None
                    assert (
                        revision.kind,
                        revision.draft_id,
                        revision.draft_revision,
                    ) == ("regenerate", draft, 2)
                    assert (
                        revision.state,
                        revision.model_id,
                        revision.model_duration_ms,
                    ) == ("failed", "reported-model", 41)
                assert "order number" in await ask(f"Show reply draft {draft}")
                preview = await ask(f"Send reply draft {draft}")
                clock += 301
                assert await confirm(preview) == BAD_CONFIRMATION
                preview = await ask(f"Send reply draft {draft}")
                alternative = await ask(f"Send reply draft {draft}")
                first_queue, second_queue = await asyncio.gather(
                    confirm(preview), confirm(alternative)
                )
                assert first_queue == second_queue
                queued = UUID(first_queue.split()[-1])
                assert conn_feedback(draft, 2) == ("negative", None)
                assert connection.execute(
                    select(OutboundJobRow.id, ReplyDraftRow.revision)
                    .join(
                        ReplyDraftRow, ReplyDraftRow.id == OutboundJobRow.reply_draft_id
                    )
                    .where(OutboundJobRow.reply_draft_id == draft)
                ).tuples().all() == [(queued, 2)]
                assert await confirm(preview) == BAD_CONFIRMATION
                async with worker._session() as session:
                    assert await session.get(ReplyDraftPayloadRow, draft) is None
                claim_email = await delivery.claim(SCOPE.actor, SCOPE.bot)
                assert claim_email and claim_email.id == queued
                prepared = await delivery.prepare(claim_email, cipher)
                assert prepared is not None
                wire = BytesParser(policy=policy.default).parsebytes(
                    mime_message(queued, prepared.from_address, prepared.content)
                )
                assert wire["In-Reply-To"] == "<parent@example.test>"
                assert wire["References"] == "<parent@example.test>"
                assert wire["To"] == "buyer@example.test"
                assert (
                    await confirm(await ask("Disable AI reply drafting for outbox"))
                    == "Mailbox AI reply authorization revoked."
                )
                assert not await delivery.permit(claim_email)
                status = (await queue.status(SCOPE, queued)).status
                assert status is not None and status.state == EmailState.REVOKED
                async with worker._session() as session:
                    assert (
                        await session.scalar(
                            select(OutboundAttemptRow.data_permitted_at).where(
                                OutboundAttemptRow.job_id == queued
                            )
                        )
                        is None
                    )
                assert await ask(f"Draft a reply to {reference}") == NO_MATCH

                enable = "Enable AI reply drafting for outbox"
                disable = "Disable AI reply drafting for outbox"
                assert (
                    await confirm(await ask(enable))
                    == "Mailbox AI reply authorization enabled."
                )
                late_id = UUID((await ask(f"Draft a reply to {reference}")).split()[-1])
                late_claim = await worker.claim_next_operation(SCOPE.actor, SCOPE.bot)
                assert late_claim is not None and late_claim.id == late_id
                assert await worker.record_model_dispatch(late_claim) is not None
                assert (
                    await confirm(await ask(disable))
                    == "Mailbox AI reply authorization revoked."
                )
                await worker.publish_generated_draft(
                    late_claim, "A late result.", envelope
                )
                async with worker._session() as session:
                    operation = await session.get(ReplyOperationRow, late_id)
                    assert (
                        operation is not None
                        and operation.state == "revoked"
                        and operation.draft_id is None
                    )

                assert (
                    await confirm(await ask(enable))
                    == "Mailbox AI reply authorization enabled."
                )
                new_id = UUID((await ask(f"Draft a reply to {reference}")).split()[-1])
                new_claim = await worker.claim_next_operation(SCOPE.actor, SCOPE.bot)
                assert new_claim is not None and new_claim.id == new_id
                assert await worker.record_model_dispatch(new_claim) is not None
                await worker.publish_generated_draft(
                    new_claim, "Thank you for your message.", envelope
                )
                new_draft = UUID(
                    (await ask(f"Show reply request {new_id}")).split()[-1]
                )
                await add_comment(new_draft, 1, 2003)
                assert (
                    await confirm(await ask(f"Discard reply draft {new_draft}"))
                    == "Reply draft discarded."
                )
                assert conn_feedback(new_draft, 1) == ("negative", None)
                assert connection.execute(
                    select(ReplyDraftRow.state, ReplyDraftRow.revision).where(
                        ReplyDraftRow.id == new_draft
                    )
                ).one() == ("discarded", 1)
                assert await ask(f"Send reply draft {new_draft}") == NO_MATCH
                async with worker._session() as session:
                    assert await session.get(ReplyDraftPayloadRow, new_draft) is None

        run(scenario())


@pytest.mark.postgres
def test_expired_model_dispatch_claim_is_never_retried() -> None:
    with isolated_database() as (url, _, _):

        async def scenario() -> None:
            async with (
                configured_queue(url) as (queue, email, _),
                scoped_store(PostgresTaskStore(url), url) as task_store,
                scoped_store(PostgresReplyRequests(url), url) as requests,
                scoped_store(PostgresReplyWorker(url), url) as worker,
            ):
                del queue
                account = await task_store.email_account(email.sender.alias)
                assert account is not None
                assert (
                    await task_store.create(
                        SCOPE.actor,
                        "reply-monitor",
                        Definition(
                            "Recovery monitor",
                            "",
                            Schedule(Frequency.INTERVAL, 1),
                            account,
                        ),
                        scope=ReminderScope(
                            SCOPE.actor, SCOPE.bot, SCOPE.chat, account
                        ),
                    )
                ).kind == OutcomeKind.CREATED
                target = await requests.policy_target(SCOPE, "outbox", True)
                assert target is not None
                assert await requests.apply_policy(
                    SCOPE, "grant", *target, "outbox", True
                )
                lookup = render_reply_request(
                    await requests.queue_request(
                        SCOPE, "discover", "discover", "outbox"
                    )
                )
                claim = await worker.claim_next_operation(SCOPE.actor, SCOPE.bot)
                assert claim and str(claim.id) in lookup
                await worker.publish_recent_references(
                    claim, 7, [RecentMessage(42, datetime.now(UTC), "Question")]
                )
                status = await requests.read_request_status(SCOPE, claim.id, True)
                ref = UUID(render_reply_request_status(status, True).split()[-1])
                response = render_reply_request(
                    await requests.queue_request(SCOPE, "draft", "draft", ref)
                )
                claim = await worker.claim_next_operation(SCOPE.actor, SCOPE.bot)
                assert claim and str(claim.id) in response
                assert await worker.record_model_dispatch(claim) is not None
                async with worker._session.begin() as session:
                    await session.execute(
                        update(ReplyOperationRow)
                        .where(ReplyOperationRow.id == claim.id)
                        .values(
                            lease_until=datetime.now(UTC) - timedelta(seconds=1),
                            claim_token=uuid4(),
                        )
                    )
                await worker.publish_generated_draft(claim, "Late reply.", None)
                async with worker._session() as session:
                    operation = await session.get(ReplyOperationRow, claim.id)
                    assert operation is not None
                    assert operation.state == "claimed" and operation.draft_id is None
                    assert operation.prompt_version_id is not None

                assert await worker.claim_next_operation(SCOPE.actor, SCOPE.bot) is None
                assert await worker.claim_next_operation(SCOPE.actor, SCOPE.bot) is None
                async with worker._session() as session:
                    operation = await session.get(ReplyOperationRow, claim.id)
                    assert operation is not None
                    assert operation.state == "failed"
                    assert operation.safe_reason == "generation_unverified"
                    assert operation.draft_id is None and operation.claim_token is None
                    assert await session.get(ReplyOperationInputRow, claim.id) is None
                assert (
                    "earlier model request could not be verified"
                    in render_reply_request_status(
                        await requests.read_request_status(SCOPE, claim.id, False),
                        False,
                    )
                )

        run(scenario())
