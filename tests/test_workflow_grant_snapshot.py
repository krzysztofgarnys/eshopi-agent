"""Exercise the committed automated reply admission trigger with real workflow approvals."""

import asyncio
import sys
from dataclasses import replace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.bot.task_confirmation import Confirmation, Origin, PreviewReply
from eshopi_agent.bot.workflows import WorkflowCommands
from eshopi_agent.persistence.tasks.scheduling import PostgresScheduledStore
from eshopi_agent.persistence.workflows.definitions import PostgresWorkflowDefinitions
from eshopi_agent.persistence.workflows.execution import PostgresWorkflowExecution
from eshopi_agent.persistence.workflows.runs import PostgresWorkflowRuns
from eshopi_agent.persistence.workflows.schedules import PostgresWorkflowSchedules
from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.worker.execution import WorkerIdentity
from eshopi_agent.workflows.definitions import parse_definition
from eshopi_agent.workflows.engine import StepHandler, WorkflowEngine
from eshopi_agent.workflows.skills import (
    Authorization,
    Effect,
    Outcome,
    Resource,
    Selector,
    SkillRegistry,
    SkillResult,
    Turn,
)
from tests.fixtures.credential_store import restricted_roles, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.fixtures.feature018 import session
from tests.fixtures.workflow_v2 import CONSUME, SELECT, SOURCE

SCOPE = Scope(4, 4, 7)
IDENTITY = WorkerIdentity(4, 7)


async def resolve(
    session: AsyncSession, scope: Scope, action: str, alias: str, lock: bool
) -> Resource | None:
    row = (
        await session.execute(
            text("""
        SELECT a.id,a.authorization_generation,g.id,ai.id
        FROM email_accounts a
        JOIN email_mailbox_grants g ON g.account_id=a.id AND g.account_generation=a.authorization_generation
        JOIN email_reply_ai_grants ai ON ai.account_id=a.id AND ai.account_generation=a.authorization_generation
        WHERE a.alias=:alias AND a.enabled AND g.action='read' AND g.revoked_at IS NULL AND ai.revoked_at IS NULL
          AND (g.actor_id,g.chat_id,g.bot_id)=(:actor,:chat,:bot)
          AND (ai.actor_id,ai.chat_id,ai.bot_id)=(g.actor_id,g.chat_id,g.bot_id)
        """),
            dict(alias=alias, actor=scope.actor, chat=scope.chat, bot=scope.bot),
        )
    ).one_or_none()
    if row is None:
        return None
    return Resource(
        id=row[0], generation=row[1], grant={"read": row[2], "reply_ai": row[3]}[action]
    )


@pytest.mark.postgres
@pytest.mark.parametrize(
    ("scheduled", "consent"), [(False, True), (True, True), (True, False)]
)
def test_generic_approval_authorizes_only_the_pinned_draft_grants(
    scheduled: bool,
    consent: bool,
) -> None:
    reader = replace(
        SELECT,
        authorization=Authorization("read", "resource"),
        selector=Selector("drafting", "limit"),
    )
    prepare = replace(
        CONSUME,
        effect=Effect.ITEM_MANAGED,
        turn=Turn(45, 40),
        authorization=Authorization("read", "resource"),
        additional_actions=("reply_ai",),
        target_input="batch",
        recurring_consent="drafting" if consent else None,
    )
    registry = SkillRegistry((reader, prepare), resolve_resource=resolve)
    source = SOURCE.replace(b"id: consume", b"id: drafting")
    account, read, ai, batch = uuid4(), uuid4(), uuid4(), uuid4()
    with isolated_database() as (url, c, _), restricted_roles(c) as roles:
        c.exec_driver_sql(
            "INSERT INTO email_accounts VALUES (%s,'shop','example.test',993,'shop',true,1)",
            (account,),
        )
        c.exec_driver_sql(
            "INSERT INTO mailbox_folder_sync(account_id,folder,scanned_through,revision,continuity_state,writer_epoch) VALUES(%s,'INBOX',0,0,'new',0)",
            (account,),
        )
        c.exec_driver_sql(
            "INSERT INTO email_mailbox_grants VALUES (%s,4,4,7,%s,1,'INBOX','read',now(),NULL)",
            (read, account),
        )
        c.exec_driver_sql(
            "INSERT INTO email_reply_ai_grants(id,actor_id,chat_id,bot_id,account_id,account_generation,mailbox,activated_at) VALUES (%s,4,4,7,%s,1,'INBOX',now())",
            (ai, account),
        )
        c.commit()

        async def verify() -> None:
            async with (
                scoped_store(PostgresWorkflowDefinitions(url), url) as owner,
                scoped_store(
                    PostgresWorkflowRuns(url, registry), url, roles["bot"]
                ) as runs,
                scoped_store(
                    PostgresWorkflowSchedules(url, registry), url, roles["bot"]
                ) as schedules,
                scoped_store(
                    PostgresScheduledStore(url, workflow_skills=registry),
                    url,
                    roles["worker"],
                ) as worker,
            ):
                await owner.save_revision(SCOPE, parse_definition(source, registry))
                cmd = WorkflowCommands(runs, Confirmation(lambda: 100), schedules)
                command = (
                    "/workflow_schedule stock@1 interval 15"
                    if scheduled
                    else "/workflow_run stock@1"
                )
                preview = await cmd.command(
                    Origin(SCOPE, "telegram:7:4:51", 100), command + " mailbox=shop", 51
                )
                assert "/confirm" in preview.text
                assert ("Authorize recurring drafting" in preview.text) == (
                    scheduled and consent
                )
                assert ("Authorize drafting for this run only" in preview.text) == (
                    not scheduled and consent
                )
                result = await cmd.confirm(SCOPE, PreviewReply(preview.text, 7, 4), 52)
                if scheduled:
                    assert "saved" in result.text
                    c.exec_driver_sql("UPDATE tasks SET next_due_at=clock_timestamp()")
                    c.commit()
                    assert await worker.materialize(IDENTITY) == 1
                    claim = await worker.claim(IDENTITY)
                    assert claim and await worker.handoff_workflow(claim, IDENTITY)
                else:
                    assert "Queued" in result.text
                async with scoped_store(
                    PostgresWorkflowExecution(url, registry), url, roles["worker"]
                ) as execution:
                    select_items = AsyncMock(
                        return_value=SkillResult(
                            Outcome.SUCCEEDED, {"batch": "fixture"}
                        )
                    )
                    engine = WorkflowEngine(
                        execution,
                        IDENTITY,
                        registry,
                        {
                            ("fixture.select", 1): StepHandler(
                                select_items, AsyncMock(return_value=True)
                            )
                        },
                    )
                    assert await engine.run_one(asyncio.Event())
                    select_items.assert_awaited_once()
                    step = await execution.claim(IDENTITY)
                    assert step and {
                        permission.resource.grant
                        for permission in step.context.approved_targets
                    } == {read, ai}
                    assert await execution.permit(
                        step, prepare, AsyncMock(return_value=True)
                    )

        asyncio.run(
            verify(),
            loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
        )

        # Only seed domain membership. The owner never writes workflow approval evidence.
        c.exec_driver_sql(
            """INSERT INTO email_processing_batches(id,run_id,producing_step,account_id,folder,actor_id,chat_id,bot_id,grant_generation,purpose,stage,selected_at,selection_limit)
            SELECT %s,id,1,%s,'INBOX',actor_id,chat_id,bot_id,%s,'drafting','candidates',now(),2 FROM workflow_runs""",
            (batch, account, read),
        )
        c.exec_driver_sql(
            """INSERT INTO email_message_sources(id,account_id,folder,uidvalidity,uid,discovered_at,disposition)
            SELECT gen_random_uuid(),%s,'INBOX',7,n,now(),'discovered' FROM generate_series(1,2) n""",
            (account,),
        )
        c.exec_driver_sql(
            """INSERT INTO email_processing_items(batch_id,source_id,ordinal,disposition,purpose,threshold_key,stage_evidence)
            SELECT %s,id,uid,'pending','drafting',0,'{}' FROM email_message_sources""",
            (batch,),
        )
        c.commit()
        draft = """INSERT INTO email_reply_operations(id,actor_id,chat_id,bot_id,account_id,account_generation,mailbox,mailbox_grant_id,
                batch_id,source_id,uidvalidity,uid,reply_ai_grant_id,kind,state,created_at,eligible_until)
            SELECT gen_random_uuid(),4,4,7,account_id,1,'INBOX',%s,%s,id,uidvalidity,uid,%s,'draft','queued',now(),now()+interval '1 hour'
            FROM email_message_sources WHERE uid=%s"""
        with session(url, roles["worker"]) as worker:
            if not consent:
                assert (
                    c.exec_driver_sql(
                        "SELECT approved_purposes FROM workflow_schedule_approvals"
                    ).scalar_one()
                    == []
                )
                with pytest.raises(IntegrityError) as missing, worker.begin_nested():
                    worker.exec_driver_sql(draft, (read, batch, ai, 1))
                assert getattr(missing.value.orig, "sqlstate", None) == "23514"
                return
            assert worker.exec_driver_sql(draft, (read, batch, ai, 1)).rowcount == 1
        if scheduled:
            assert c.exec_driver_sql(
                "SELECT approved_purposes FROM workflow_schedule_approvals"
            ).scalar_one() == ["drafting"]
        replacement = uuid4()
        c.exec_driver_sql("UPDATE email_reply_ai_grants SET revoked_at=now()")
        c.exec_driver_sql(
            "INSERT INTO email_reply_ai_grants(id,actor_id,chat_id,bot_id,account_id,account_generation,mailbox,activated_at) VALUES (%s,4,4,7,%s,1,'INBOX',now())",
            (replacement, account),
        )
        c.commit()
        with session(url, roles["worker"]) as worker:
            for grant in (ai, replacement):
                with pytest.raises(IntegrityError) as denied, worker.begin_nested():
                    worker.exec_driver_sql(draft, (read, batch, grant, 2))
                assert getattr(denied.value.orig, "sqlstate", None) == "23514"
