import asyncio
import json
from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock, MagicMock, Mock

import pytest
from sqlalchemy import select
from telegram import Bot, Chat, Message, Update, User
from telegram.error import TimedOut

from eshopi_agent.bot.conversational_email_replies import ConversationalReplies
from eshopi_agent.bot.email_reply_commands import ReplyCommands
from eshopi_agent.bot.reply_messages import render_reply_policy_change
from eshopi_agent.bot.result_notifications import deliver_one
from eshopi_agent.bot.runtime import TaskMode, handle_update
from eshopi_agent.bot.task_confirmation import Confirmation, Origin, PreviewReply
from eshopi_agent.bot.task_management import TaskManagement, TaskReply
from eshopi_agent.bot.tools import Scope
from eshopi_agent.integrations.imap import RecentMessage, reply_envelope
from eshopi_agent.integrations.openai_reply import OpenAIEmailReply
from eshopi_agent.persistence.conversation.context import PostgresConversationContext
from eshopi_agent.persistence.conversation.models import ResultNotificationRow
from eshopi_agent.persistence.conversation.result_notifications import (
    PostgresResultNotifications,
)
from eshopi_agent.persistence.email.outbound_execution import PostgresOutboundWorker
from eshopi_agent.persistence.email.outbound_queue import PostgresOutboundQueue
from eshopi_agent.persistence.email.reply_execution import PostgresReplyWorker
from eshopi_agent.persistence.email.reply_models import (
    DraftFeedbackRow,
    ReplyOperationInputRow,
    ReplyOperationRow,
)
from eshopi_agent.persistence.email.reply_store import PostgresReplyRequests
from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.shared.conversation_views import Presentation
from eshopi_agent.shared.email_message import MailContent
from eshopi_agent.shared.outbound_email import ApprovedEmail, EmailState
from eshopi_agent.shared.reply_rendering import PHRASES, Language, ReplyChoice
from eshopi_agent.shared.tasks import Definition, Frequency, ReminderScope, Schedule
from eshopi_agent.worker import email_reply_service
from tests.fixtures.credential_store import restricted_roles, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.fixtures.outbound_email import configured_queue
from tests.test_scheduled_repository import run

SCOPE = Scope(100, 101, 102)


@pytest.mark.postgres
def test_private_reply_flow_has_automatic_results_and_revision_bound_controls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with isolated_database() as (url, conn, _), restricted_roles(conn) as roles:

        async def scenario() -> None:
            bot_role, worker_role = roles["bot"], roles["worker"]
            async with (
                configured_queue(url, roles["credential_operator"], bot_role) as (
                    _,
                    email,
                    cipher,
                ),
                scoped_store(PostgresTaskStore(url), url, bot_role) as task_store,
                scoped_store(
                    PostgresReplyRequests(url, notifications=True), url, bot_role
                ) as requests,
                scoped_store(
                    PostgresOutboundQueue(url, notifications=True), url, bot_role
                ) as outbound,
                scoped_store(PostgresReplyWorker(url), url, worker_role) as worker,
                scoped_store(PostgresOutboundWorker(url), url, worker_role) as smtp,
                scoped_store(
                    PostgresConversationContext(url), url, bot_role
                ) as context,
                scoped_store(
                    PostgresResultNotifications(url), url, bot_role
                ) as notifications,
            ):
                alias = email.sender.alias
                target = await task_store.email_account(alias)
                assert target is not None
                await task_store.create(
                    SCOPE.actor,
                    "context-monitor",
                    Definition(
                        "Outbox monitor", "", Schedule(Frequency.INTERVAL, 1), target
                    ),
                    scope=ReminderScope(SCOPE.actor, SCOPE.bot, SCOPE.chat, target),
                )
                policy = await requests.policy_target(SCOPE, alias, True)
                assert policy is not None
                changed = await requests.apply_policy(
                    SCOPE, "context-policy", *policy, alias, True
                )
                assert (
                    render_reply_policy_change(changed, True)
                    == "Mailbox AI reply authorization enabled."
                )
                flow = ConversationalReplies(context, requests, outbound, ())
                await context.expire()
                confirmation = Confirmation()
                commands = ReplyCommands(requests, outbound)
                update_id = 0
                posts: list[Presentation] = []

                async def post(scope: Scope, result: Presentation) -> int:
                    assert scope == SCOPE
                    posts.append(result)
                    return 1000 + len(posts)

                def origin() -> Origin:
                    nonlocal update_id
                    update_id += 1
                    return Origin(
                        SCOPE,
                        f"telegram:102:101:{update_id}",
                        int(datetime.now(UTC).timestamp()),
                    )

                async def say(text: str, anchor: int | None = None) -> Presentation:
                    event = origin()
                    result = await flow.text(
                        event, text, update_id, anchor, confirmation
                    )
                    assert result is not None
                    return result

                assert (
                    "list here" in (await say(f"Show me recent email in {alias}")).text
                )
                lookup = await worker.claim_next_operation(SCOPE.actor, SCOPE.bot)
                assert lookup is not None
                await worker.publish_recent_references(
                    lookup, 7, [RecentMessage(42, datetime.now(UTC), "Question")]
                )
                assert await deliver_one(notifications, SCOPE.actor, SCOPE.bot, post)
                assert "1. Question" in posts[-1].text
                assert not await deliver_one(
                    notifications, SCOPE.actor, SCOPE.bot, post
                )
                assert (
                    "opublikuję"
                    in (await say("Odpisz na pierwszy e-mail", 1001)).text.lower()
                )
                draft_claim = await worker.claim_next_operation(SCOPE.actor, SCOPE.bot)
                assert (
                    draft_claim is not None
                    and await worker.record_model_dispatch(draft_claim) is not None
                )
                envelope = reply_envelope(
                    b"From: buyer@example.test\r\nMessage-ID: <parent@example.test>\r\n\r\n",
                    "Question",
                )
                assert envelope is not None
                await worker.publish_generated_draft(
                    draft_claim,
                    "Hello.\n\nPlease share your order number.",
                    envelope,
                    (0, 8),
                )
                assert await deliver_one(notifications, SCOPE.actor, SCOPE.bot, post)
                assert posts[-1].buttons[3].label == "Wyślij"
                stale_button = posts[-1].buttons[3].token
                assert [button.label for button in posts[-1].buttons[4:]] == [
                    "Pomocna",
                    "Niepomocna",
                ]
                positive = posts[-1].buttons[4].token
                assert (
                    "zapisana"
                    in (
                        await flow.callback(
                            origin(), positive, update_id, 1002, confirmation
                        )
                    ).text
                )
                assert (
                    "już"
                    in (
                        await flow.callback(
                            origin(), positive, update_id, 1002, confirmation
                        )
                    ).text
                )

                # The next Bot instance reads focus from PostgreSQL.
                flow = ConversationalReplies(context, requests, outbound, ())
                shortened = await say("Make it shorter")
                assert "Please share your order number." in shortened.text
                assert shortened.view_id is not None
                await context.bind(shortened.view_id, SCOPE, 1100)
                choices = await flow.callback(
                    origin(), shortened.buttons[5].token, update_id, 1100, confirmation
                )
                assert choices.view_id is not None and len(choices.buttons) == 5
                await context.bind(choices.view_id, SCOPE, 1101)
                comment = await flow.callback(
                    origin(), choices.buttons[3].token, update_id, 1101, confirmation
                )
                assert comment.view_id is not None
                await context.bind(comment.view_id, SCOPE, 1102)
                assert (
                    "without email text"
                    in (
                        await flow.feedback_reply(
                            SCOPE, 1102, "From: fixture@example.test", "en"
                        )
                    ).text
                )
                assert (
                    "saved"
                    in (
                        await flow.feedback_reply(
                            SCOPE, 1102, "I expected more detail.", "en"
                        )
                    ).text
                )
                event = origin()
                stale = await flow.callback(
                    event, stale_button, update_id, 1002, confirmation
                )
                assert "unavailable" in stale.text or "niedostępny" in stale.text

                chat = Chat(SCOPE.chat, "private")
                bot_user = User(SCOPE.bot, "Reply Bot", True)
                actor = User(SCOPE.actor, "Operator", False)
                bot = MagicMock(spec=Bot)
                bot.send_message = AsyncMock(
                    return_value=Message(
                        3000,
                        datetime.now(UTC),
                        chat,
                        from_user=bot_user,
                        text="Revision requested",
                    )
                )
                service = MagicMock(spec=TaskManagement)
                service.confirmation = confirmation
                service.propose = AsyncMock(
                    return_value=TaskReply("Routed to Task Management")
                )
                language_changes: tuple[tuple[str, Language, MailContent], ...] = (
                    (
                        "Napisz odpowiedź po polsku i poproś o numer zamówienia.",
                        "pl",
                        MailContent("Order question", "Could you check my order?"),
                    ),
                    (
                        "Please write the reply in English.\n- Parcel location: Krakow\n"
                        "- Tracking number: 9999111\nDo not ask the customer for additional information.",
                        "en",
                        MailContent(
                            "Pytanie o zamówienie",
                            "Czy możesz sprawdzić moje zamówienie?",
                        ),
                    ),
                )
                for index, (instruction, language, original) in enumerate(
                    language_changes
                ):
                    normalized = " ".join(instruction.split())
                    facts = (
                        ["Parcel location: Krakow", "Tracking number: 9999111"]
                        if index
                        else []
                    )
                    reviewed = await say("Review this draft")
                    assert reviewed.view_id is not None
                    await context.bind(reviewed.view_id, SCOPE, 2000 + index)
                    event = origin()
                    prompt = await flow.callback(
                        event,
                        reviewed.buttons[1].token,
                        update_id,
                        2000 + index,
                        confirmation,
                    )
                    prompt_message = None
                    if index:
                        assert prompt.view_id is not None
                        await context.bind(prompt.view_id, SCOPE, 2100)
                        prompt_message = Message(
                            2100,
                            datetime.now(UTC),
                            chat,
                            from_user=bot_user,
                            text=prompt.text,
                        )
                    origin()
                    user_message = Message(
                        update_id,
                        datetime.now(UTC),
                        chat,
                        from_user=actor,
                        text=instruction,
                        reply_to_message=prompt_message,
                    )
                    update = Update(update_id, message=user_message)
                    mode = TaskMode(SCOPE.bot, cast(TaskManagement, service), flow)
                    await handle_update(bot, update, SCOPE.actor, task_mode=mode)
                    await handle_update(bot, update, SCOPE.actor, task_mode=mode)
                    service.propose.assert_not_awaited()
                    async with worker._session() as session:
                        request_id = await session.scalar(
                            select(ReplyOperationRow.id).where(
                                ReplyOperationRow.state == "queued"
                            )
                        )
                        assert request_id is not None
                        operation = (
                            await session.execute(
                                select(
                                    ReplyOperationRow.kind,
                                    ReplyOperationInputRow.language,
                                    ReplyOperationInputRow.instructions,
                                    ReplyOperationInputRow.facts,
                                )
                                .join(
                                    ReplyOperationInputRow,
                                    ReplyOperationInputRow.operation_id
                                    == ReplyOperationRow.id,
                                )
                                .where(ReplyOperationRow.state == "queued")
                            )
                        ).one()
                    assert tuple(operation) == (
                        "regenerate",
                        language,
                        normalized,
                        facts,
                    )
                    with monkeypatch.context() as patch:
                        patch.setattr(
                            email_reply_service,
                            "read_reply_source",
                            AsyncMock(return_value=(original, envelope)),
                        )
                        async with OpenAIEmailReply(
                            "fixture-key", "fixture-model"
                        ) as provider:
                            parse = AsyncMock(
                                return_value=Mock(
                                    status="completed",
                                    model="reported-reply-model",
                                    output_parsed=ReplyChoice(
                                        language=language,
                                        phrases=["order_number", "details"],
                                    ),
                                )
                            )
                            patch.setattr(provider._client.responses, "parse", parse)
                            processor = email_reply_service.EmailReplyService(
                                worker,
                                provider,
                                cipher,
                                SCOPE.actor,
                                SCOPE.bot,
                                (),
                            )
                            assert await processor.run_one(asyncio.Event())
                            async with worker._session() as session:
                                observed = await session.get(
                                    ReplyOperationRow, request_id
                                )
                                assert observed is not None
                                assert observed.model_id == "reported-reply-model"
                                assert observed.model_duration_ms is not None
                                assert observed.model_duration_ms >= 0
                            assert conn.execute(
                                select(
                                    DraftFeedbackRow.draft_revision,
                                    DraftFeedbackRow.rating,
                                    DraftFeedbackRow.comment,
                                ).order_by(DraftFeedbackRow.draft_revision)
                            ).tuples().all()[:2] == [
                                (1, "positive", None),
                                (2, "negative", None),
                            ]
                            parse.assert_awaited_once()
                            assert parse.await_args is not None
                            model_input = parse.await_args.kwargs
                            assert (
                                f"Set the output language to {language} regardless"
                                in model_input["instructions"]
                            )
                            assert json.loads(model_input["input"][0]["content"]) == {
                                "email": {
                                    "subject": original.subject,
                                    "body": original.body,
                                },
                                "facts": {str(i): fact for i, fact in enumerate(facts)},
                                "language_override": language,
                                "revision_instructions": normalized,
                            }
                            assert (
                                "Do not select order_number or details."
                                in model_input["instructions"]
                            ) == bool(facts)
                    assert await deliver_one(
                        notifications, SCOPE.actor, SCOPE.bot, post
                    )
                    for phrase in ("order_number", "details"):
                        assert (PHRASES[language][phrase] in posts[-1].text) == (
                            not facts
                        )
                    assert all(fact in posts[-1].text for fact in facts)
                    result = posts[-1]
                    menu = await flow.callback(
                        origin(),
                        result.buttons[5].token,
                        update_id,
                        1000 + len(posts),
                        confirmation,
                    )
                    assert menu.view_id is not None
                    await context.bind(menu.view_id, SCOPE, 2200 + index)
                    await flow.callback(
                        origin(),
                        menu.buttons[0 if index == 0 else 4].token,
                        update_id,
                        2200 + index,
                        confirmation,
                    )

                origin()
                unrelated = Message(
                    update_id,
                    datetime.now(UTC),
                    chat,
                    from_user=actor,
                    text="List my reminders",
                )
                await handle_update(
                    bot,
                    Update(update_id, message=unrelated),
                    SCOPE.actor,
                    task_mode=mode,
                )
                service.propose.assert_awaited_once()

                assert conn.execute(
                    select(DraftFeedbackRow.draft_revision, DraftFeedbackRow.reason)
                    .where(DraftFeedbackRow.draft_revision >= 3)
                    .order_by(DraftFeedbackRow.draft_revision)
                ).tuples().all() == [(3, "factual_issue"), (4, None)]
                preview = await say("Send this reply")
                assert "/confirm" in preview.text
                assert await smtp.claim(SCOPE.actor, SCOPE.bot) is None
                approval = confirmation.verify(
                    SCOPE, PreviewReply(preview.text, SCOPE.bot, SCOPE.chat)
                )
                assert approval is not None
                assert "Email queued." in await commands.confirm(approval)
                queued_reply = ApprovedEmail.model_validate_json(
                    approval.intent.arguments
                )
                draft_id = queued_reply.reply_draft_id
                draft_revision = queued_reply.reply_revision
                assert draft_id is not None and draft_revision is not None
                status = await requests.delivery_status(SCOPE, draft_id, draft_revision)
                assert status is not None and status.state == EmailState.QUEUED
                assert (
                    await requests.delivery_status(SCOPE, draft_id, draft_revision - 1)
                    is None
                )
                assert (
                    await requests.delivery_status(
                        Scope(SCOPE.actor, SCOPE.chat + 1, SCOPE.bot),
                        draft_id,
                        draft_revision,
                    )
                    is None
                )
                assert (
                    confirmation.verify(
                        SCOPE, PreviewReply(preview.text, SCOPE.bot, SCOPE.chat)
                    )
                    is None
                )
                claimed = await smtp.claim(SCOPE.actor, SCOPE.bot)
                assert claimed is not None
                prepared = await smtp.prepare(claimed, cipher)
                assert prepared is not None
                assert (
                    prepared.content.body
                    == "Parcel location: Krakow\n\nTracking number: 9999111"
                )
                assert await smtp.permit(claimed)
                assert await smtp.finish(claimed, "accepted", permitted=True)
                assert await deliver_one(notifications, SCOPE.actor, SCOPE.bot, post)
                assert "Accepted by SMTP server" in posts[-1].text
                assert not await deliver_one(
                    notifications, SCOPE.actor, SCOPE.bot, post
                )
                async with notifications._session() as session:
                    states = (
                        await session.scalars(select(ResultNotificationRow.state))
                    ).all()
                    assert list(states) == ["delivered"] * 5

                await say("Reply to the first email", 1001)
                revoked = await worker.claim_next_operation(SCOPE.actor, SCOPE.bot)
                assert revoked is not None
                revoke_grant = await requests.policy_target(SCOPE, alias, False)
                assert revoke_grant is not None
                changed = await requests.apply_policy(
                    SCOPE, "context-revoke", *revoke_grant, alias, False
                )
                assert (
                    render_reply_policy_change(changed, False)
                    == "Mailbox AI reply authorization revoked."
                )
                assert await worker.authorize_source_read(revoked, cipher) is None
                assert await deliver_one(notifications, SCOPE.actor, SCOPE.bot, post)
                assert "unavailable" in posts[-1].text
                assert alias not in posts[-1].text
                assert not posts[-1].buttons

                await say(f"Show me recent email in {alias}")
                unverified = await worker.claim_next_operation(SCOPE.actor, SCOPE.bot)
                assert unverified is not None
                await worker.publish_recent_references(unverified, 7, [])
                attempts = 0

                async def timed_out(scope: Scope, result: Presentation) -> int:
                    nonlocal attempts
                    assert scope == SCOPE
                    attempts += 1
                    raise TimedOut()

                assert await deliver_one(
                    notifications, SCOPE.actor, SCOPE.bot, timed_out
                )
                assert not await deliver_one(
                    notifications, SCOPE.actor, SCOPE.bot, timed_out
                )
                assert attempts == 1
                async with notifications._session() as session:
                    state = await session.scalar(
                        select(ResultNotificationRow.state).where(
                            ResultNotificationRow.source_id == unverified.id
                        )
                    )
                    assert state == "uncertain"

        run(scenario())
