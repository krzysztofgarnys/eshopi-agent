import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import time
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import OperationalError

from eshopi_agent.bot.task_confirmation import Confirmation, Origin, PreviewReply
from eshopi_agent.bot.task_management import BAD_CONFIRMATION
from eshopi_agent.bot.workflows import WorkflowCommands
from eshopi_agent.persistence.tasks import scheduling
from eshopi_agent.persistence.tasks.scheduling import PostgresScheduledStore
from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.persistence.workflows import schedules as schedule_store
from eshopi_agent.persistence.workflows.definitions import PostgresWorkflowDefinitions
from eshopi_agent.persistence.workflows.execution import PostgresWorkflowExecution
from eshopi_agent.persistence.workflows.runs import (
    PostgresWorkflowRuns,
    enqueue_workflow_occurrence,
)
from eshopi_agent.persistence.workflows.schedules import PostgresWorkflowSchedules
from eshopi_agent.shared.delivery import DeliveryResult, ResultKind
from eshopi_agent.shared.tasks import Change, OutcomeKind, StoreUnavailable
from eshopi_agent.shared.tasks import Outcome as TaskOutcome
from eshopi_agent.worker.execution import WorkerIdentity, execute_one
from eshopi_agent.workflows.adapters import workflow_handlers
from eshopi_agent.workflows.definitions import parse_definition
from eshopi_agent.workflows.engine import StepHandler, WorkflowEngine
from eshopi_agent.workflows.schedule import (
    PAUSE_WORKFLOW,
    SCHEDULE_WORKFLOW,
    parse_cadence,
)
from eshopi_agent.workflows.skills import (
    WORKFLOW_SKILLS,
    ContractModel,
    Effect,
    ExecutionContext,
    InventoryOutput,
    Outcome,
    RetryPolicy,
    Skill,
    SkillRegistry,
    SkillResult,
)
from tests.fixtures.credential_store import restricted_roles, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.test_workflow_definitions import workflow_yaml
from tests.test_workflow_import_repository import SCOPE

IDENTITY = WorkerIdentity(SCOPE.actor, SCOPE.bot)
WRONG_BOT = WorkerIdentity(SCOPE.actor, SCOPE.bot + 1)


@pytest.mark.parametrize("settlement", ["pause", "revoke", "rebind"])
@pytest.mark.parametrize("claimed", [False, True])
@pytest.mark.postgres
def test_obsolete_occurrence_is_settled_with_its_grant(
    settlement: str, claimed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):

        def due() -> None:
            connection.exec_driver_sql(
                "UPDATE tasks SET next_due_at = clock_timestamp() - interval '62 minutes'"
            )
            connection.commit()

        async def verify() -> None:
            async with scoped_store(PostgresWorkflowDefinitions(url), url) as owner:
                await owner.save_revision(SCOPE, parse_definition(workflow_yaml()))
                await owner.save_revision(
                    SCOPE,
                    parse_definition(
                        workflow_yaml().replace(b"name: Report", b"name: Updated")
                    ),
                )
            async with (
                scoped_store(PostgresWorkflowSchedules(url), url, roles["bot"]) as bot,
                scoped_store(
                    PostgresScheduledStore(url), url, roles["worker"]
                ) as worker,
            ):
                schedule = parse_cadence("interval 15")
                request = await bot.prepare_schedule(SCOPE, "daily-report", 1, schedule)
                assert request is not None
                assert (
                    await bot.apply(SCOPE, "telegram:7:4:1", SCHEDULE_WORKFLOW, request)
                    == "saved"
                )
                due()
                before = connection.exec_driver_sql(
                    "SELECT next_due_at FROM tasks"
                ).scalar_one()
                connection.commit()
                assert await worker.materialize(WRONG_BOT) == 0
                assert (
                    connection.exec_driver_sql(
                        "SELECT next_due_at FROM tasks"
                    ).scalar_one()
                    == before
                )
                assert (
                    connection.exec_driver_sql(
                        "SELECT count(*) FROM missed_occurrence_summaries"
                    ).scalar_one()
                    == 0
                )
                connection.commit()
                assert await worker.materialize(IDENTITY) == 1
                assert await worker.claim(WRONG_BOT) is None
                claim = await worker.claim(IDENTITY) if claimed else None
                old = await bot.prepare_pause(SCOPE, "daily-report")
                assert old is not None

                async def mutate() -> None:
                    if settlement == "pause":
                        assert (
                            await bot.apply(
                                SCOPE, "telegram:7:4:2", PAUSE_WORKFLOW, old
                            )
                            == "saved"
                        )
                    elif settlement == "revoke":
                        assert old.current.task_id and old.current.generation
                        assert await bot.revoke(
                            SCOPE, old.current.task_id, old.current.generation
                        )
                    else:
                        rebind = await bot.prepare_schedule(
                            SCOPE, "daily-report", 2, schedule
                        )
                        assert rebind is not None
                        assert (
                            await bot.apply(
                                SCOPE, "telegram:7:4:2", SCHEDULE_WORKFLOW, rebind
                            )
                            == "saved"
                        )

                entered, release = asyncio.Event(), asyncio.Event()
                cancel_generation = schedule_store._cancel_generation

                async def delayed_cancel(*args: Any) -> None:
                    entered.set()
                    await release.wait()
                    await cancel_generation(*args)

                with monkeypatch.context() as patch:
                    patch.setattr(schedule_store, "_cancel_generation", delayed_cancel)
                    async with asyncio.TaskGroup() as group:
                        group.create_task(mutate())
                        await asyncio.wait_for(entered.wait(), 5)
                        if claim is None:
                            claim = await asyncio.wait_for(worker.claim(IDENTITY), 5)
                            assert claim is not None
                        stale = group.create_task(
                            worker.handoff_workflow(claim, IDENTITY)
                        )
                        await asyncio.sleep(0)
                        release.set()
                    assert stale.result() is None
                assert connection.exec_driver_sql(
                    "SELECT status, reason, ready_at, claim_token, claim_until FROM scheduled_occurrences"
                ).one() == ("canceled", "grant_revoked", None, None, None)
                connection.commit()
                assert (
                    await bot.apply(SCOPE, "telegram:7:4:3", PAUSE_WORKFLOW, old)
                    == "denied"
                )
                if settlement != "rebind":
                    request = await bot.prepare_schedule(
                        SCOPE, "daily-report", 2, schedule
                    )
                    assert request is not None
                    assert (
                        await bot.apply(
                            SCOPE, "telegram:7:4:4", SCHEDULE_WORKFLOW, request
                        )
                        == "saved"
                    )
                due()
                assert await worker.materialize(IDENTITY) == 1
                assert await execute_one(worker, IDENTITY, {}, asyncio.Event())
                assert (
                    connection.exec_driver_sql(
                        "SELECT count(*) FROM workflow_runs WHERE trigger_kind = 'scheduled'"
                    ).scalar_one()
                    == 1
                )
                assert (
                    connection.exec_driver_sql(
                        "SELECT count(*) FROM scheduled_occurrences WHERE status='completed' AND reason='workflow_enqueued'"
                    ).scalar_one()
                    == 1
                )

        asyncio.run(
            verify(),
            loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
        )


@pytest.mark.postgres
@pytest.mark.parametrize(
    ("reference", "scenario"),
    [
        ("daily-email-monitoring-report", "delivered"),
        ("stock-count-fixture", "delivered"),
        ("stock-count-fixture", "uncertain"),
        ("stock-count-fixture", "revoked"),
    ],
)
def test_reference_schedule_hands_off_one_pinned_run_and_one_report(
    reference: str,
    scenario: str,
) -> None:
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):
        email_id, disabled_id = uuid4(), uuid4()
        if reference == "daily-email-monitoring-report":
            for account, alias, enabled in (
                (email_id, "private-alias", True),
                (disabled_id, "private-disabled", False),
            ):
                connection.exec_driver_sql(
                    "INSERT INTO email_accounts (id,alias,host,port,login,enabled,authorization_generation) "
                    "VALUES (%s,%s,'private-host.test',993,%s,%s,1)",
                    (account, alias, alias, enabled),
                )
            for account, state, bot_id in (
                (email_id, "enabled", SCOPE.bot),
                (email_id, "paused", SCOPE.bot),
                (disabled_id, "paused", WRONG_BOT.bot),
                (disabled_id, "paused", None),
            ):
                task_id = uuid4()
                connection.exec_driver_sql(
                    "INSERT INTO tasks (id, owner_id, task_type, email_account_id, name, "
                    "frequency, interval_minutes, state) VALUES (%s,4,'email_monitor',%s,'private-monitor','interval',60,%s)",
                    (task_id, account, state),
                )
                if bot_id is not None:
                    connection.exec_driver_sql(
                        "INSERT INTO reminder_delivery_grants "
                        "(id,task_id,actor_id,chat_id,bot_id,action,email_account_id,account_generation,authorized_at) "
                        "VALUES (%s,%s,4,4,%s,'email_read_notify',%s,1,now())",
                        (uuid4(), task_id, bot_id, account),
                    )
            connection.commit()

        class StockInputs(ContractModel):
            counts: dict[str, int]

        async def stock(
            inputs: ContractModel, context: ExecutionContext
        ) -> SkillResult:
            assert isinstance(inputs, StockInputs)
            return SkillResult(
                Outcome.SUCCEEDED,
                InventoryOutput(sections={"Stock": inputs.counts}).model_dump(
                    mode="json"
                ),
            )

        registry = SkillRegistry(
            (
                *WORKFLOW_SKILLS.descriptors,
                Skill(
                    "fixture.stock_counts",
                    1,
                    "Stock fixture",
                    StockInputs,
                    InventoryOutput,
                    Effect.PURE,
                    None,
                    RetryPolicy(1, 5),
                ),
            )
        )
        examples = Path(
            "specs/017-workflow-engine-foundation/contracts/workflow-definition.md"
        )
        yaml_examples = examples.read_text(encoding="utf-8").split("```yaml\n")
        source = (
            yaml_examples[1 if reference == "daily-email-monitoring-report" else 2]
            .split("```")[0]
            .encode()
        )

        async def verify() -> None:
            async with scoped_store(PostgresWorkflowDefinitions(url), url) as owner:
                await owner.save_revision(SCOPE, parse_definition(source, registry))
                await owner.save_revision(
                    SCOPE,
                    parse_definition(
                        source.replace(b"name: ", b"name: Changed "), registry
                    ),
                )
            async with (
                scoped_store(
                    PostgresWorkflowSchedules(url, registry), url, roles["bot"]
                ) as schedules,
                scoped_store(
                    PostgresWorkflowRuns(url, registry), url, roles["bot"]
                ) as bot,
                scoped_store(
                    PostgresScheduledStore(url, workflow_skills=registry),
                    url,
                    roles["worker"],
                ) as first,
                scoped_store(
                    PostgresScheduledStore(url, workflow_skills=registry),
                    url,
                    roles["worker"],
                ) as second,
                scoped_store(
                    PostgresWorkflowExecution(url), url, roles["worker"]
                ) as execution,
                scoped_store(PostgresTaskStore(url), url, roles["worker"]) as inventory,
            ):
                now = datetime.now(UTC).replace(second=0, microsecond=0)
                commands = WorkflowCommands(bot, Confirmation(), schedules)
                preview = await commands.command(
                    Origin(SCOPE, "telegram:7:4:51", int(time())),
                    f"/workflow_schedule {reference}@1 daily {now:%H:%M} UTC",
                    51,
                )
                assert "Authorize recurring runs" in preview.text
                reply = PreviewReply(preview.text, SCOPE.bot, SCOPE.chat)
                assert (
                    await commands.confirm(SCOPE, reply, 52)
                ).text == "Workflow schedule saved."
                assert (
                    await commands.confirm(SCOPE, reply, 53)
                ).text == BAD_CONFIRMATION
                task_id = connection.exec_driver_sql(
                    "UPDATE tasks SET next_due_at=%s WHERE task_type='workflow' RETURNING id",
                    (now,),
                ).scalar_one()
                connection.commit()
                async with scoped_store(
                    PostgresTaskStore(url), url, roles["bot"]
                ) as legacy:
                    assert all(
                        task.id != task_id for task in await legacy.list(SCOPE.actor)
                    )
                    for selector in (task_id, reference):
                        missing = await legacy.resolve(SCOPE.actor, selector)
                        assert (
                            isinstance(missing, TaskOutcome)
                            and missing.kind is OutcomeKind.MISSING
                        )
                    result = await legacy.change(
                        SCOPE.actor, "telegram:7:4:61", task_id, Change.DELETE
                    )
                    assert result.kind is OutcomeKind.MISSING

                assert (
                    sum(
                        await asyncio.gather(
                            first.materialize(IDENTITY), second.materialize(IDENTITY)
                        )
                    )
                    == 1
                )
                sender = AsyncMock(
                    return_value=(
                        DeliveryResult(ResultKind.UNCERTAIN)
                        if scenario == "uncertain"
                        else DeliveryResult(ResultKind.DELIVERED, reference="103")
                    )
                )
                stop = asyncio.Event()
                handlers = dict(workflow_handlers(inventory, sender, IDENTITY, ()))
                handlers[("fixture.stock_counts", 1)] = StepHandler(stock)
                if reference == "stock-count-fixture":
                    del handlers[("email.monitoring_inventory", 1)]
                assert (
                    sum(
                        await asyncio.gather(
                            execute_one(first, IDENTITY, {}, stop),
                            execute_one(second, IDENTITY, {}, stop),
                        )
                    )
                    == 1
                )
                sender.assert_not_awaited()
                run_id = connection.exec_driver_sql(
                    "SELECT id FROM workflow_runs"
                ).scalar_one()
                assert (
                    connection.exec_driver_sql(
                        "SELECT count(*) FROM execution_attempts"
                    ).scalar_one()
                    == 0
                )
                connection.exec_driver_sql(
                    "UPDATE tasks SET next_due_at=%s WHERE id=%s", (now, task_id)
                )
                connection.commit()
                assert await second.materialize(IDENTITY) == 0
                engine = WorkflowEngine(execution, IDENTITY, registry, handlers)
                for _ in range(2):
                    assert await engine.run_one(stop)
                if scenario == "revoked":
                    pause = await commands.command(
                        Origin(SCOPE, "telegram:7:4:55", int(time())),
                        f"/workflow_pause {reference}",
                        55,
                    )
                    assert (
                        await commands.confirm(
                            SCOPE, PreviewReply(pause.text, SCOPE.bot, SCOPE.chat), 56
                        )
                    ).text == "Workflow schedule paused."
                assert await engine.run_one(stop)
                assert not await engine.run_one(stop)
                view = await bot.status(SCOPE, run_id)
                assert view is not None
                assert view.trigger == "scheduled" and view.revision == 1
                if scenario == "revoked":
                    sender.assert_not_awaited()
                    assert (
                        view.status == "blocked"
                        and view.steps[-1].reason == "authorization_denied"
                    )
                    assert await second.materialize(IDENTITY) == 0
                    return
                sender.assert_awaited_once()
                if scenario == "uncertain":
                    assert (
                        view.status == "review_required"
                        and view.steps[-1].attempts[0].outcome == "uncertain"
                    )
                    assert await second.materialize(IDENTITY) == 0
                    return
                call = sender.await_args
                assert call is not None
                destination, text = call.args
                assert destination == SCOPE.chat
                if reference == "daily-email-monitoring-report":
                    assert "enabled: 1" in text and "disabled: 1" in text
                    assert "active: 1" in text and "paused: 1" in text
                    assert "private-" not in text
                else:
                    assert "available: 4" in text and "reserved: 2" in text
                assert view.status == "succeeded"
                assert all(step.status == "succeeded" for step in view.steps)
                assert (
                    connection.exec_driver_sql(
                        "SELECT provider_reference FROM workflow_step_attempts WHERE position=3"
                    ).scalar_one()
                    == "103"
                )

        asyncio.run(
            verify(),
            loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
        )


@pytest.mark.postgres
def test_failed_handoff_rolls_back_run_and_leaves_existing_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def verify() -> None:
        with isolated_database() as (url, connection, _):
            async with (
                scoped_store(PostgresWorkflowDefinitions(url), url) as owner,
                scoped_store(PostgresWorkflowSchedules(url), url) as bot,
                scoped_store(PostgresScheduledStore(url), url) as scheduler,
            ):
                await owner.save_revision(SCOPE, parse_definition(workflow_yaml()))
                request = await bot.prepare_schedule(
                    SCOPE, "daily-report", 1, parse_cadence("interval 15")
                )
                assert request is not None
                assert (
                    await bot.apply(
                        SCOPE, "telegram:7:4:81", SCHEDULE_WORKFLOW, request
                    )
                    == "saved"
                )
                connection.exec_driver_sql(
                    "UPDATE tasks SET next_due_at=clock_timestamp()"
                )
                connection.commit()
                assert await scheduler.materialize(IDENTITY) == 1
                claim = await scheduler.claim(IDENTITY)
                assert claim is not None

                async def insert_then_fail(*args: Any, **kwargs: Any) -> UUID:
                    assert (
                        await enqueue_workflow_occurrence(*args, **kwargs) is not None
                    )
                    raise OperationalError("injected", None, OSError("test rollback"))

                with monkeypatch.context() as patch:
                    patch.setattr(
                        scheduling, "enqueue_workflow_occurrence", insert_then_fail
                    )
                    with pytest.raises(StoreUnavailable):
                        await scheduler.handoff_workflow(claim, IDENTITY)
                assert (
                    connection.exec_driver_sql(
                        "SELECT count(*) FROM workflow_runs"
                    ).scalar_one()
                    == 0
                )
                assert connection.exec_driver_sql(
                    "SELECT status, claim_token FROM scheduled_occurrences"
                ).one() == ("claimed", claim.token)
                assert await scheduler.handoff_workflow(claim, IDENTITY) is not None
                assert await scheduler.handoff_workflow(claim, IDENTITY) is None

    asyncio.run(
        verify(),
        loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
    )


@pytest.mark.postgres
def test_workflow_materialization_uses_existing_dst_gap_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def verify() -> None:
        with isolated_database() as (url, connection, _):
            async with (
                scoped_store(PostgresWorkflowDefinitions(url), url) as owner,
                scoped_store(PostgresWorkflowSchedules(url), url) as bot,
                scoped_store(PostgresScheduledStore(url), url) as scheduler,
            ):
                await owner.save_revision(SCOPE, parse_definition(workflow_yaml()))
                request = await bot.prepare_schedule(
                    SCOPE, "daily-report", 1, parse_cadence("daily 02:30 Europe/Warsaw")
                )
                assert request is not None
                assert (
                    await bot.apply(
                        SCOPE, "telegram:7:4:91", SCHEDULE_WORKFLOW, request
                    )
                    == "saved"
                )
                cursor = datetime(2024, 3, 30, 1, 30, tzinfo=UTC)
                connection.exec_driver_sql("UPDATE tasks SET next_due_at=%s", (cursor,))
                connection.commit()

                async def now(_session: object) -> datetime:
                    return datetime(2024, 3, 31, 1, 1, tzinfo=UTC)

                with monkeypatch.context() as patch:
                    patch.setattr(scheduling, "database_now", now)
                    assert await scheduler.materialize(IDENTITY) == 1
                assert connection.exec_driver_sql(
                    "SELECT next_due_at FROM tasks"
                ).scalar_one() == datetime(2024, 4, 1, 0, 30, tzinfo=UTC)
                assert (
                    connection.exec_driver_sql(
                        "SELECT count(*) FROM missed_occurrence_summaries WHERE kind='local_time_gap'"
                    ).scalar_one()
                    == 1
                )
                assert (
                    connection.exec_driver_sql(
                        "SELECT count(*) FROM scheduled_occurrences"
                    ).scalar_one()
                    == 0
                )

    asyncio.run(
        verify(),
        loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
    )


@pytest.mark.postgres
def test_parameterized_schedule_identity_replay_and_retirement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from collections.abc import AsyncIterator
    from contextlib import asynccontextmanager

    from sqlalchemy.ext.asyncio import AsyncSession

    from tests.fixtures.workflow_v2 import Catalog, repeated

    catalog = Catalog(SCOPE)
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):

        async def verify() -> None:
            async with (
                scoped_store(PostgresWorkflowDefinitions(url), url) as owner,
                scoped_store(
                    PostgresWorkflowSchedules(url, catalog.registry), url, roles["bot"]
                ) as bot,
                scoped_store(
                    PostgresWorkflowSchedules(url, catalog.registry), url, roles["bot"]
                ) as second,
                scoped_store(
                    PostgresWorkflowRuns(url, catalog.registry), url, roles["bot"]
                ) as runs,
                scoped_store(
                    PostgresScheduledStore(url, workflow_skills=catalog.registry),
                    url,
                    roles["worker"],
                ) as worker,
            ):
                await owner.save_revision(
                    SCOPE, parse_definition(repeated(), catalog.registry)
                )
                now = 1000
                confirmation = Confirmation(lambda: now)
                commands = WorkflowCommands(runs, confirmation, bot)
                other = WorkflowCommands(runs, confirmation, second)

                async def preview(key: int, command: str) -> PreviewReply:
                    text = (
                        await commands.command(
                            Origin(SCOPE, f"telegram:7:4:{key}", now), command, key
                        )
                    ).text
                    return PreviewReply(text, SCOPE.bot, SCOPE.chat)

                create = "/workflow_schedule stock@1 interval 15 mailbox=shop"
                assert "/confirm" not in (await preview(10, create)).text
                create += " limit=3"
                reply = await preview(11, create)
                assert "/confirm" in reply.text
                assert (
                    await commands.confirm(
                        SCOPE, PreviewReply(reply.text + "x", 7, 4), 12
                    )
                ).text == BAD_CONFIRMATION
                a, b = await asyncio.gather(
                    commands.confirm(SCOPE, reply, 13), other.confirm(SCOPE, reply, 14)
                )
                task = connection.exec_driver_sql("select id from tasks").scalar_one()
                assert (
                    str(task) in a.text and a.text == b.text and str(task) in reply.text
                )
                assert (
                    await commands.confirm(SCOPE, await preview(11, create), 16)
                ).text == BAD_CONFIRMATION
                original = bot._session.begin

                @asynccontextmanager
                async def lost() -> AsyncIterator[AsyncSession]:
                    async with original() as session:
                        yield session
                    raise OperationalError("commit", None, OSError())

                fresh = await preview(17, create)
                with monkeypatch.context() as patch:
                    patch.setattr(bot._session, "begin", lost)
                    result = await commands.confirm(SCOPE, fresh, 18)
                sibling = connection.exec_driver_sql(
                    "select id from tasks where id<>%s", (task,)
                ).scalar_one()
                assert str(sibling) in result.text
                listing = await preview(19, "/workflows")
                assert all(
                    x in listing.text for x in (str(task), str(sibling), "shop", "15")
                )
                choices = await preview(20, "/workflow_pause stock")
                assert (
                    "/confirm" not in choices.text
                    and str(sibling) in choices.text
                    and str(task) in choices.text
                )
                edit = f"/workflow_schedule schedule:{task} stock@1 interval 20 mailbox=support"
                assert "/confirm" not in (await preview(21, edit)).text
                stale = await preview(22, edit + " limit=3")
                pause = await preview(23, f"/workflow_pause schedule:{task}")
                assert "paused" in (await commands.confirm(SCOPE, pause, 24)).text
                assert (
                    await commands.confirm(SCOPE, stale, 25)
                ).text == BAD_CONFIRMATION
                assert "/confirm" not in (await preview(26, edit)).text
                resume = await preview(27, edit + " limit=3")
                assert str(task) in (await commands.confirm(SCOPE, resume, 28)).text
                assert (await commands.confirm(SCOPE, reply, 29)).text == a.text
                assert "paused" in (await commands.confirm(SCOPE, pause, 30)).text
                assert (
                    connection.exec_driver_sql(
                        "select count(*) from tasks where state='enabled'"
                    ).scalar_one()
                    == 2
                )
                connection.exec_driver_sql(
                    "update tasks set next_due_at=clock_timestamp() where id=%s",
                    (task,),
                )
                connection.commit()
                assert await worker.materialize(IDENTITY) == 1
                claim = await worker.claim(IDENTITY)
                assert claim
                run = await worker.handoff_workflow(claim, IDENTITY)
                assert run
                assert connection.exec_driver_sql(
                    "select effective_parameters, trigger_instant=o.due_at from workflow_runs r join scheduled_occurrences o on r.occurrence_id=o.id"
                ).one() == ({"mailbox": "support", "limit": 3}, True)
                current = await bot.prepare_pause(SCOPE, f"schedule:{task}")
                assert current
                assert await bot.retire(SCOPE, "telegram:7:4:31", current) == "saved"
                assert await bot.retire(SCOPE, "telegram:7:4:31", current) == "saved"
                assert (await commands.confirm(SCOPE, reply, 32)).text == a.text
                assert (await commands.confirm(SCOPE, resume, 33)).text.endswith(
                    str(task) + "."
                )
                assert (
                    connection.exec_driver_sql("select id from tasks").scalar_one()
                    == sibling
                )
                assert (
                    connection.exec_driver_sql(
                        "select count(*) from workflow_schedule_approvals"
                    ).scalar_one()
                    == 3
                )
                assert await bot.prepare_pause(SCOPE, "stock")
                now += 300
                assert (
                    await commands.confirm(SCOPE, reply, 34)
                ).text == BAD_CONFIRMATION
                async with scoped_store(
                    PostgresWorkflowExecution(url, catalog.registry),
                    url,
                    roles["worker"],
                ) as execution:
                    old = await execution.claim(IDENTITY)
                    assert old and old.context.run_id == run
                    assert (
                        await execution.permit(
                            old,
                            catalog.registry.descriptors[0],
                            AsyncMock(return_value=True),
                        )
                        is None
                    )

        asyncio.run(
            verify(),
            loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
        )


@pytest.mark.postgres
def test_conflicting_pinned_limits_and_singleton_creation_race() -> None:
    from tests.fixtures.workflow_v2 import Catalog, repeated

    catalog = Catalog(SCOPE)
    registry = SkillRegistry(
        (*catalog.registry.descriptors, *WORKFLOW_SKILLS.descriptors),
        resolve_resource=catalog.resolve,
    )
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):

        async def verify() -> None:
            async with (
                scoped_store(PostgresWorkflowDefinitions(url), url) as owner,
                scoped_store(
                    PostgresWorkflowSchedules(url, registry), url, roles["bot"]
                ) as bot,
                scoped_store(
                    PostgresScheduledStore(url, workflow_skills=registry),
                    url,
                    roles["worker"],
                ) as worker,
            ):
                await owner.save_revision(SCOPE, parse_definition(workflow_yaml()))
                await owner.save_revision(
                    SCOPE,
                    parse_definition(repeated(b"parameter: other", True), registry),
                )
                cadence = parse_cadence("interval 5")
                left = await bot.prepare_schedule(SCOPE, "daily-report", 1, cadence)
                right = await bot.prepare_schedule(SCOPE, "daily-report", 1, cadence)
                assert left and right
                assert sorted(
                    await asyncio.gather(
                        bot.apply(SCOPE, "telegram:7:4:51", SCHEDULE_WORKFLOW, left),
                        bot.apply(SCOPE, "telegram:7:4:52", SCHEDULE_WORKFLOW, right),
                    )
                ) == ["denied", "saved"]
                assert (
                    await bot.prepare_schedule(
                        SCOPE, "stock", 1, cadence, ["mailbox=shop"]
                    )
                    is None
                )
                request = await bot.prepare_schedule(
                    SCOPE, "stock", 1, cadence, ["mailbox=shop", "limit=3"]
                )
                assert request and request.proposed_task_id
                assert (
                    await bot.apply(
                        SCOPE, "telegram:7:4:53", SCHEDULE_WORKFLOW, request
                    )
                    == "saved"
                )
                # Corrupt only the owner's disposable fixture. Handoff must fail closed.
                connection.exec_driver_sql(
                    "UPDATE workflow_schedule_approvals SET effective_parameters=jsonb_set(effective_parameters,'{limit}','2') WHERE task_id=%s",
                    (request.proposed_task_id,),
                )
                connection.exec_driver_sql(
                    "UPDATE tasks SET next_due_at=clock_timestamp() WHERE id=%s",
                    (request.proposed_task_id,),
                )
                connection.commit()
                assert await worker.materialize(IDENTITY) == 1
                claim = await worker.claim(IDENTITY)
                assert claim and await worker.handoff_workflow(claim, IDENTITY) is None
                assert (
                    connection.exec_driver_sql(
                        "select count(*) from workflow_runs"
                    ).scalar_one()
                    == 0
                )
                assert (
                    connection.exec_driver_sql(
                        "select count(*) from mutation_receipts"
                    ).scalar_one()
                    == 2
                )

        asyncio.run(
            verify(),
            loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
        )


@pytest.mark.postgres
def test_calendar_context_uses_original_due_day_and_schedule_zone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic import Field

    from eshopi_agent.workflows.skills import ParameterRule

    class Calendar(ContractModel):
        zone: str = Field(min_length=1, max_length=128)

    descriptor = Skill(
        "fixture.calendar",
        1,
        "Period",
        Calendar,
        Calendar,
        Effect.PURE,
        None,
        RetryPolicy(1, 5),
        parameters=(ParameterRule("zone", "timezone"),),
        reporting_input="zone",
    )
    registry = SkillRegistry((descriptor,))
    source = b"""format_version: 2
workflow: {id: period, name: Period}
parameters:
  zone: {type: string, required: false, default: UTC, min_length: 1, max_length: 128}
steps:
  - {id: period, skill: fixture.calendar, contract_version: 1, inputs: {zone: {parameter: zone}}}
"""
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):

        async def verify() -> None:
            async with (
                scoped_store(PostgresWorkflowDefinitions(url), url) as owner,
                scoped_store(
                    PostgresWorkflowSchedules(url, registry), url, roles["bot"]
                ) as bot,
                scoped_store(
                    PostgresScheduledStore(url, workflow_skills=registry),
                    url,
                    roles["worker"],
                ) as worker,
            ):
                await owner.save_revision(SCOPE, parse_definition(source, registry))
                cadence = parse_cadence("daily 08:00 Europe/Warsaw")
                assert not await bot.prepare_schedule(
                    SCOPE, "period", 1, cadence, ["zone=UTC"]
                )
                assert not await bot.prepare_schedule(
                    SCOPE, "period", 1, parse_cadence("interval 5"), ["zone=No/Zone"]
                )
                request = await bot.prepare_schedule(SCOPE, "period", 1, cadence)
                assert (
                    request
                    and request.start
                    and request.start.reporting_zones == {"period": "Europe/Warsaw"}
                )
                assert (
                    await bot.apply(
                        SCOPE, "telegram:7:4:58", SCHEDULE_WORKFLOW, request
                    )
                    == "saved"
                )
                due = datetime(2024, 4, 1, 6, tzinfo=UTC)
                connection.exec_driver_sql("UPDATE tasks SET next_due_at=%s", (due,))
                connection.commit()
                with monkeypatch.context() as patch:
                    patch.setattr(
                        scheduling, "database_now", AsyncMock(return_value=due)
                    )
                    assert await worker.materialize(IDENTITY) == 1
                claim = await worker.claim(IDENTITY)
                assert claim
                run = await worker.handoff_workflow(claim, IDENTITY)
                assert run
                values, window, expected = connection.exec_driver_sql(
                    """select effective_parameters,reporting_windows->'period',((o.due_at at time zone 'Europe/Warsaw')::date-1)::text from workflow_runs r join scheduled_occurrences o on r.occurrence_id=o.id"""
                ).one()
                assert (
                    values == {"zone": "UTC"}
                    and window["zone"] == "Europe/Warsaw"
                    and window["start"].startswith(expected)
                )
                assert (
                    window["start"] == "2024-03-31T00:00:00+01:00"
                    and window["end"] == "2024-04-01T00:00:00+02:00"
                )

        asyncio.run(
            verify(),
            loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
        )
