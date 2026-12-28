import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import event, insert, select, update

from eshopi_agent import prompt_improvement, prompt_ops
from eshopi_agent.bot.tools import Scope
from eshopi_agent.integrations.imap import RecentMessage
from eshopi_agent.persistence.conversation.context import PostgresConversationContext
from eshopi_agent.persistence.email.reply_execution import PostgresReplyWorker
from eshopi_agent.persistence.email.reply_models import (
    DraftFeedbackRow,
    ReplyAIGrantRow,
    ReplyDraftRow,
    ReplyOperationRow,
    ReplyReferenceRow,
)
from eshopi_agent.persistence.email.reply_store import PostgresReplyRequests
from eshopi_agent.persistence.prompts.versions import PromptStore
from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.prompt_eval_cases import DATASETS, ReplyCase, content_id
from eshopi_agent.shared.conversation_views import Target, View
from eshopi_agent.shared.tasks import Definition, Frequency, ReminderScope, Schedule
from tests.fixtures.credential_store import restricted_roles, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.fixtures.outbound_email import configured_queue
from tests.test_prompt_improvement_recommendation import case_results
from tests.test_scheduled_repository import run

SCOPE = Scope(100, 101, 102)


@pytest.mark.postgres
def test_retained_feedback_drives_additive_synthetic_regression(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    parent = DATASETS[1]
    added = ReplyCase(
        "verify-return-date",
        "Return question",
        "When will the sample parcel be collected?",
        ("Collection is scheduled for Thursday.",),
        ("State the Thursday collection date.",),
    )
    extension = replace(
        parent,
        cases=(*parent.cases, added),
        feedback_theme_cases=(("factual_issue", added.id),),
    )
    extension = replace(extension, revision=content_id(extension))
    datasets = (*DATASETS, extension)
    monkeypatch.setattr(prompt_ops, "DATASETS", datasets)
    monkeypatch.setattr("eshopi_agent.prompt_eval.DATASETS", datasets)

    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):
        monkeypatch.setenv(
            "ESHOPI_DATABASE_URL", url.render_as_string(hide_password=False)
        )
        monkeypatch.setenv("OPENAI_API_KEY", "fixture-provider")
        monkeypatch.setenv("OPENAI_MODEL", "fixture-model")

        statements: list[str] = []

        @asynccontextmanager
        async def observed_store() -> AsyncIterator[PromptStore]:
            async with scoped_store(PromptStore(url), url) as store:
                event.listen(
                    store._engine.sync_engine,
                    "before_cursor_execute",
                    lambda _conn, _cursor, statement, _params, _ctx, _multiple: (
                        statements.append(statement)
                    ),
                )
                yield store

        monkeypatch.setattr(prompt_ops, "PromptStore", lambda _: observed_store())

        async def seed_feedback() -> None:
            async with (
                configured_queue(url, roles["credential_operator"], roles["bot"]) as (
                    _,
                    email,
                    _,
                ),
                scoped_store(PostgresTaskStore(url), url, roles["bot"]) as tasks,
                scoped_store(PostgresReplyRequests(url), url, roles["bot"]) as requests,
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
                    "improvement-monitor",
                    Definition(
                        "Outbox monitor", "", Schedule(Frequency.INTERVAL, 1), account
                    ),
                    scope=ReminderScope(SCOPE.actor, SCOPE.bot, SCOPE.chat, account),
                )
                target = await requests.policy_target(SCOPE, alias, True)
                assert target is not None
                await requests.apply_policy(
                    SCOPE, "improvement-policy", *target, alias, True
                )

                await requests.queue_request(SCOPE, uuid4().hex, "discover", alias)
                lookup = await worker.claim_next_operation(SCOPE.actor, SCOPE.bot)
                assert lookup is not None
                await worker.publish_recent_references(
                    lookup, 7, [RecentMessage(42, datetime.now(UTC), "Question")]
                )
                reference = connection.execute(
                    select(ReplyReferenceRow.id)
                ).scalar_one()
                connection.commit()

                history: tuple[tuple[str | None, dict[str, str | int]], ...] = (
                    ("factual_issue", {"state": "discarded"}),
                    ("missing_context", {"state": "queued"}),
                    ("missing_context", {"revision": 2}),
                    (None, {}),
                )
                for index, (reason, lifecycle) in enumerate(history, start=1):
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
                        work, "Private draft sentinel for feedback test.", None
                    )
                    draft_id = connection.execute(
                        select(ReplyOperationRow.draft_id).where(
                            ReplyOperationRow.id == work.id
                        )
                    ).scalar_one()
                    assert draft_id is not None
                    action = "feedback_comment" if reason is None else reason
                    view_action = (
                        "feedback_comment" if reason is None else "feedback_choices"
                    )
                    bound = Target(view_action, draft_id, 1)
                    view = await context.prepare(
                        SCOPE, View("Fixture prompt", (bound,)), "en"
                    )
                    assert view.view_id is not None
                    await context.bind(view.view_id, SCOPE, index)
                    if reason is None:
                        assert (
                            await requests.save_feedback(
                                SCOPE,
                                view.view_id,
                                index,
                                bound,
                                action,
                                comment="Private comment sentinel.",
                            )
                            == "saved"
                        )
                    else:
                        # The repository records an accepted, structured rating after a guarded
                        # callback. Seed the two prevalidated structured choices as audit rows.
                        connection.execute(
                            insert(DraftFeedbackRow).values(
                                draft_id=draft_id,
                                draft_revision=1,
                                rating="negative",
                                reason=reason,
                                created_at=datetime.now(UTC),
                            )
                        )
                    connection.execute(
                        update(ReplyDraftRow)
                        .where(ReplyDraftRow.id == draft_id)
                        .values(
                            expires_at=datetime.now(UTC) - timedelta(seconds=1),
                            **lifecycle,
                        )
                    )
                    connection.commit()
                    if reason is None:
                        await worker.expire_reply_data()

        run(seed_feedback())
        grant_id = connection.execute(select(ReplyAIGrantRow.id)).scalar_one()
        assert isinstance(grant_id, UUID)
        assert all(
            item is None
            for item in connection.execute(select(DraftFeedbackRow.comment)).scalars()
        )
        connection.commit()
        # Exercise the original reviewed definition first.
        evaluator = AsyncMock(
            side_effect=[
                case_results(parent),
                case_results(extension, added.id),
                case_results(extension),
            ]
        )
        monkeypatch.setattr(prompt_ops, "evaluate", evaluator)
        monkeypatch.setattr(prompt_improvement, "evaluate", evaluator)
        requests = AsyncMock(return_value="Synthetic candidate quality guidance.")
        monkeypatch.setattr(prompt_improvement, "propose", requests)
        args = ["--capability", "reply", "--judge-model", "fixture-judge"]
        assert (
            prompt_ops.main(
                [
                    "evaluate",
                    *args,
                    "--dataset",
                    parent.revision,
                    "--version",
                    "baseline-v1",
                ]
            )
            == 0
        )
        assert json.loads(capsys.readouterr().out)["state"] == "complete"
        invocation = [
            "improve",
            *args,
            "--dataset",
            extension.revision,
            "--feedback-grant",
            str(grant_id),
            "--approve-provider-processing",
        ]
        assert prompt_ops.main(invocation) == 0
        result = json.loads(capsys.readouterr().out)
        assert result["outcome"] == "consider_activation"
        assert result["feedback_counts"] == {
            "factual_issue": 1,
            "missing_context": 2,
            "unknown": 1,
        }
        assert result["uncovered_feedback_themes"] == ["missing_context"]
        assert result["comparison"]["baseline_passes"] == len(parent.cases)
        assert result["comparison"]["candidate_passes"] == len(extension.cases)
        assert [
            item["case_id"]
            for item in result["comparison"]["cases"]
            if item["change"] == "improvement"
        ] == [added.id]
        assert (
            result["baseline_dataset_revision"]
            == result["candidate_dataset_revision"]
            == extension.revision
        )
        assert not any(
            forbidden in query.lower()
            for query in statements
            for forbidden in (
                "email_draft_feedback.comment",
                "email_reply_draft_payloads",
                "email_reply_operation_inputs",
                "outbound_payload",
            )
        )
        assert requests.await_args is not None
        proposal_input = requests.await_args.args[2]
        assert "Private" not in repr(proposal_input)
        assert str(grant_id) not in repr(proposal_input)
        assert prompt_ops.main(["list", "--capability", "reply"]) == 0
        assert (
            json.loads(capsys.readouterr().out)["activation_id"]
            == result["baseline_activation"]
        )

        # Switch to the parent so the scored failure on the extension cannot
        # stand in for the selected feedback.
        invocation[invocation.index(extension.revision)] = parent.revision

        async def revoke_during_proposal(*_args: object) -> str:
            connection.execute(
                update(ReplyAIGrantRow)
                .where(ReplyAIGrantRow.id == grant_id)
                .values(revoked_at=datetime.now(UTC))
            )
            connection.commit()
            return "Candidate proposed before revocation."

        revoke = AsyncMock(side_effect=revoke_during_proposal)
        monkeypatch.setattr(prompt_improvement, "propose", revoke)
        assert prompt_ops.main(invocation) == 1
        interrupted = json.loads(capsys.readouterr().out)
        assert interrupted["reason"] == "evidence_changed"
        assert "candidate_version" not in interrupted
        assert "feedback_counts" not in interrupted
        assert prompt_ops.main(invocation) == 0
        denied = json.loads(capsys.readouterr().out)
        assert denied["outcome"] == "insufficient_evidence"
        assert denied["feedback_counts"] == {}
        assert requests.await_count == 1
        assert revoke.await_count == 1
