import asyncio
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from time import time
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.bot.task_confirmation import Confirmation, Origin, PreviewReply
from eshopi_agent.bot.workflows import WorkflowCommands
from eshopi_agent.persistence.workflows.definitions import PostgresWorkflowDefinitions
from eshopi_agent.persistence.workflows.execution import (
    PostgresWorkflowExecution,
    StepCompletion,
)
from eshopi_agent.persistence.workflows.models import WorkflowAttemptRow
from eshopi_agent.persistence.workflows.runs import PostgresWorkflowRuns
from eshopi_agent.worker.execution import WorkerIdentity
from eshopi_agent.worker.runtime import WorkerStore, run_worker
from eshopi_agent.workflows.definitions import parse_definition
from eshopi_agent.workflows.engine import StepHandler, WorkflowEngine
from eshopi_agent.workflows.skills import (
    Authorization,
    ContractModel,
    Effect,
    ExecutionContext,
    Outcome,
    RetryPolicy,
    Skill,
    SkillRegistry,
    SkillResult,
)
from tests.fixtures.credential_store import restricted_roles, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.test_workflow_run_repository import KEY, SCOPE

DEFINITION = b"""
format_version: 1
workflow: {id: stock-check, name: Stock check}
steps:
  - id: count
    skill: fixture.stock_count
    contract_version: 1
    inputs: {item: {literal: on}}
  - id: record
    skill: fixture.stock_result
    contract_version: 1
    inputs: {count: {from: {step: count, path: [count]}}}
"""


class StockInput(ContractModel):
    item: str


class Count(ContractModel):
    count: int


@pytest.mark.postgres
@pytest.mark.parametrize(
    ("scenario", "terminal"),
    [
        ("ok", "succeeded"),
        ("denied", "blocked"),
        ("bad_output", "failed"),
        ("missing", "failed"),
        ("missing_contract", "failed"),
    ],
)
def test_worker_executes_only_authorized_pinned_steps(
    tmp_path: Path,
    scenario: str,
    terminal: str,
) -> None:
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):
        contract = SkillRegistry(
            (
                Skill(
                    "fixture.stock_count",
                    1,
                    "Read stock",
                    StockInput,
                    Count,
                    Effect.SCOPED_READ,
                    Authorization("read_stock", "deployment_scope"),
                    RetryPolicy(1, 5),
                ),
                Skill(
                    "fixture.stock_result",
                    1,
                    "Record stock result",
                    Count,
                    Count,
                    Effect.PURE,
                    None,
                    RetryPolicy(1, 5),
                ),
            )
        )
        called: list[object] = []
        entered = asyncio.Event()
        resume = asyncio.Event()

        async def count(
            inputs: ContractModel, context: ExecutionContext
        ) -> SkillResult:
            assert isinstance(inputs, StockInput) and context.scope == SCOPE
            called.append(inputs.item)
            if scenario == "ok":
                entered.set()
                await resume.wait()
            return SkillResult(
                Outcome.SUCCEEDED, {"count": 4 if scenario != "bad_output" else "4"}
            )

        async def record(
            inputs: ContractModel, context: ExecutionContext
        ) -> SkillResult:
            assert isinstance(inputs, Count) and context.scope == SCOPE
            called.append(inputs.count)
            return SkillResult(Outcome.SUCCEEDED, {"count": inputs.count})

        async def authorize(
            _session: AsyncSession, context: ExecutionContext, requested: Authorization
        ) -> bool:
            return (
                context.scope == SCOPE
                and requested.action == "read_stock"
                and scenario != "denied"
            )

        async def verify() -> None:
            path = tmp_path / "stock.yaml"
            path.write_bytes(DEFINITION)
            async with scoped_store(PostgresWorkflowDefinitions(url), url) as owner:
                ref = await owner.save_revision(
                    SCOPE, parse_definition(path.read_bytes(), contract)
                )
            path.unlink()
            async with scoped_store(
                PostgresWorkflowRuns(url, contract), url, roles["bot"]
            ) as bot:
                commands = WorkflowCommands(bot, Confirmation())
                preview = await commands.command(
                    Origin(SCOPE, KEY, int(time())),
                    f"/workflow_run {ref.slug}@{ref.revision}",
                    31,
                )
                reply = PreviewReply(preview.text, SCOPE.bot, SCOPE.chat)
                accepted = await commands.confirm(SCOPE, reply, 32)
                assert accepted.text.startswith("Queued workflow run ")
                run_id = UUID(accepted.text.split()[3].rstrip("."))
                assert str(run_id) in (await commands.confirm(SCOPE, reply, 33)).text
                handlers = {
                    ("fixture.stock_count", 1): StepHandler(count, authorize),
                    ("fixture.stock_result", 1): StepHandler(record),
                }
                if scenario == "missing":
                    del handlers[("fixture.stock_count", 1)]
                engine_registry = (
                    SkillRegistry(contract.descriptors[1:])
                    if scenario == "missing_contract"
                    else contract
                )
                stop = asyncio.Event()
                async with scoped_store(
                    PostgresWorkflowExecution(url), url, roles["worker"]
                ) as worker:
                    assert not await WorkflowEngine(
                        worker, WorkerIdentity(9, SCOPE.bot), contract, handlers
                    ).run_one(stop)
                    engine = WorkflowEngine(
                        worker,
                        WorkerIdentity(SCOPE.actor, SCOPE.bot),
                        engine_registry,
                        handlers,
                    )
                    if scenario == "ok":
                        processing = asyncio.create_task(engine.run_one(stop))
                        await asyncio.wait_for(entered.wait(), 5)
                        try:
                            assert not await engine.run_one(stop)
                        finally:
                            resume.set()
                        assert await processing
                    else:
                        assert await engine.run_one(stop)
                    view = await bot.status(SCOPE, run_id)
                    assert view is not None and view.steps[0].attempt_count == 1
                    if scenario == "ok":
                        assert (
                            view.status == "running" and view.steps[1].status == "ready"
                        )
                async with scoped_store(
                    PostgresWorkflowExecution(url), url, roles["worker"]
                ) as restarted:
                    engine = WorkflowEngine(
                        restarted,
                        WorkerIdentity(SCOPE.actor, SCOPE.bot),
                        contract,
                        handlers,
                    )
                    assert await engine.run_one(stop) is (scenario == "ok")
                    assert not await engine.run_one(stop)
                result = await bot.status(SCOPE, run_id)
                assert result is not None and result.status == terminal
                assert result.steps[1].status == (
                    "succeeded" if scenario == "ok" else "skipped"
                )

        asyncio.run(
            verify(),
            loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
        )
        assert called == (
            ["on", 4]
            if scenario == "ok"
            else ["on"]
            if scenario == "bad_output"
            else []
        )


@pytest.mark.postgres
@pytest.mark.parametrize("intent_commits", [False, True])
def test_external_intent_is_verified_before_call_and_uncertainty_stops_run(
    intent_commits: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):
        skill = Skill(
            "fixture.stock_count",
            1,
            "Fixture effect",
            StockInput,
            Count,
            Effect.EXTERNAL_EFFECT,
            Authorization("fixture_effect", "private_chat"),
            RetryPolicy(1, 5),
        )
        recorder = Skill(
            "fixture.stock_result",
            1,
            "Fixture successor",
            Count,
            Count,
            Effect.PURE,
            None,
            RetryPolicy(1, 5),
        )
        registry = SkillRegistry((skill, recorder))
        calls: list[ExecutionContext] = []

        async def effect(
            _inputs: ContractModel, context: ExecutionContext
        ) -> SkillResult:
            calls.append(context)
            return SkillResult(Outcome.UNCERTAIN)

        async def authorize(
            _session: AsyncSession, context: ExecutionContext, required: Authorization
        ) -> bool:
            return context.scope == SCOPE and required.target == "private_chat"

        async def verify() -> None:
            async with scoped_store(PostgresWorkflowDefinitions(url), url) as owner:
                await owner.save_revision(SCOPE, parse_definition(DEFINITION, registry))
            async with (
                scoped_store(
                    PostgresWorkflowRuns(url, registry), url, roles["bot"]
                ) as bot,
                scoped_store(
                    PostgresWorkflowExecution(url), url, roles["worker"]
                ) as worker,
            ):
                start = await bot.prepare(SCOPE, "stock-check", 1)
                assert start is not None
                admission = await bot.admit(SCOPE, KEY, start)
                assert admission.run_id is not None
                identity = WorkerIdentity(SCOPE.actor, SCOPE.bot)
                claim = await worker.claim(identity)
                assert claim is not None
                stale = replace(
                    claim, context=replace(claim.context, attempt_token=uuid4())
                )
                assert not await worker.finish(
                    stale, StepCompletion(Outcome.FAILED, "invalid_inputs")
                )

                # Reuse the preselected claim and inject a fault only when the intent is written.
                monkeypatch.setattr(worker, "claim", AsyncMock(return_value=claim))
                original = worker._session.begin
                injected = False

                @asynccontextmanager
                async def ambiguous_intent() -> AsyncIterator[AsyncSession]:
                    nonlocal injected
                    async with original() as session:
                        yield session
                        inject = not injected and any(
                            isinstance(row, WorkflowAttemptRow)
                            and row.intent_at is not None
                            for row in session.dirty
                        )
                        injected = injected or inject
                        if inject and not intent_commits:
                            raise OperationalError(
                                "commit", None, OSError("test rollback")
                            )
                    if inject:
                        raise OperationalError(
                            "commit", None, OSError("test lost acknowledgment")
                        )

                engine = WorkflowEngine(
                    worker,
                    identity,
                    registry,
                    {(skill.identifier, skill.version): StepHandler(effect, authorize)},
                )
                with monkeypatch.context() as patch:
                    patch.setattr(worker._session, "begin", ambiguous_intent)
                    assert await engine.run_one(asyncio.Event())
                assert injected
                view = await bot.status(SCOPE, admission.run_id)
                assert view is not None
                if intent_commits:
                    assert view.status == "review_required"
                    assert view.steps[0].attempts[0].outcome == "uncertain"
                    assert view.steps[1].status == "skipped"
                else:
                    assert (
                        view.status == "running" and view.steps[0].status == "claimed"
                    )
                    assert view.steps[1].status == "pending"
            async with scoped_store(
                PostgresWorkflowExecution(url), url, roles["worker"]
            ) as restarted:
                assert await restarted.claim(identity) is None

        asyncio.run(
            verify(),
            loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
        )
        assert len(calls) == int(intent_commits)


def test_worker_runtime_gives_workflows_a_turn_after_legacy_work() -> None:
    async def verify() -> None:
        store = MagicMock(spec=WorkerStore)
        store.recover.return_value = 0
        store.materialize.return_value = 0
        store.claim.return_value = None
        stop = asyncio.Event()
        workflows = MagicMock(spec=WorkflowEngine)

        async def workflow_turn(event: asyncio.Event) -> bool:
            store.materialize.assert_awaited_once()
            store.claim.assert_awaited_once()
            event.set()
            return True

        workflows.run_one.side_effect = workflow_turn
        await run_worker(
            store, WorkerIdentity(SCOPE.actor, SCOPE.bot), {}, stop, workflows=workflows
        )
        workflows.run_one.assert_awaited_once_with(stop)

    asyncio.run(verify())


@pytest.mark.postgres
@pytest.mark.parametrize("lease", [30, 45])
def test_imported_v2_restart_and_checkpoint_budget(tmp_path: Path, lease: int) -> None:
    from tests.fixtures.workflow_v2 import SOURCE, Catalog

    catalog = Catalog(SCOPE, lease)
    registry = catalog.registry
    seen: list[tuple[str, int]] = []
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):

        async def select_stock(
            inputs: ContractModel, ctx: ExecutionContext
        ) -> SkillResult:
            values = inputs.model_dump(exclude_unset=True)
            assert "enabled" not in values
            if ctx.attempt <= 3:
                return SkillResult(Outcome.CHECKPOINTED, retry_after_seconds=0)
            if ctx.attempt == 4:
                return SkillResult(Outcome.TRANSIENT_NOT_APPLIED)
            seen.append((values["alias"], values["limit"]))
            return SkillResult(Outcome.SUCCEEDED, {"batch": values["alias"]})

        async def consume(inputs: ContractModel, ctx: ExecutionContext) -> SkillResult:
            assert inputs.model_dump()["batch"] == seen[-1][0]
            return SkillResult(Outcome.SUCCEEDED, inputs.model_dump())

        async def verify() -> None:
            path = tmp_path / "fixture.yaml"
            async with (
                scoped_store(PostgresWorkflowDefinitions(url), url) as owner,
                scoped_store(
                    PostgresWorkflowRuns(url, registry), url, roles["bot"]
                ) as bot,
            ):
                for revision, source in enumerate(
                    (SOURCE, SOURCE.replace(b"default: 2", b"default: 5")), 1
                ):
                    path.write_bytes(source)
                    definition = parse_definition(path.read_bytes(), registry)
                    ref = await owner.save_revision(SCOPE, definition)
                    assert await owner.save_revision(SCOPE, definition) == ref
                    path.unlink()
                    request = await bot.prepare(
                        SCOPE, "stock", revision, ["mailbox=shop"]
                    )
                    assert (
                        request
                        and (
                            await bot.admit(SCOPE, f"telegram:7:4:{revision}", request)
                        ).created
                    )
                request = await bot.prepare(
                    SCOPE, "stock", 1, ["mailbox=support", "limit=4"]
                )
                assert request and (await bot.admit(SCOPE, KEY, request)).created
            for _ in range(18):
                connection.exec_driver_sql(
                    "UPDATE workflow_step_runs SET ready_at=now() WHERE status='retry_wait'"
                )
                connection.commit()
                async with scoped_store(
                    PostgresWorkflowExecution(url, registry), url, roles["worker"]
                ) as worker:
                    engine = WorkflowEngine(
                        worker,
                        WorkerIdentity(SCOPE.actor, SCOPE.bot),
                        registry,
                        {
                            ("fixture.select", 1): StepHandler(
                                select_stock, AsyncMock(return_value=True)
                            ),
                            ("fixture.consume", 1): StepHandler(consume),
                        },
                    )
                    assert await engine.run_one(asyncio.Event())

        asyncio.run(
            verify(),
            loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
        )
        assert sorted(seen) == [("shop", 2), ("shop", 5), ("support", 4)]
        assert (
            connection.exec_driver_sql(
                "select count(*) from workflow_step_attempts where outcome='checkpointed' and intent_at is null and finished_at is not null"
            ).scalar_one()
            == 9
        )
        assert (
            connection.exec_driver_sql(
                "select count(*) from workflow_runs where status='succeeded'"
            ).scalar_one()
            == 3
        )


@pytest.mark.postgres
def test_recovery_rechecks_selection_before_any_new_work() -> None:
    from tests.fixtures.workflow_v2 import Catalog, repeated

    catalog = Catalog(SCOPE)
    registry = catalog.registry

    async def verify() -> None:
        with (
            isolated_database() as (url, connection, _),
            restricted_roles(connection) as roles,
        ):
            async with (
                scoped_store(PostgresWorkflowDefinitions(url), url) as owner,
                scoped_store(
                    PostgresWorkflowRuns(url, registry), url, roles["bot"]
                ) as bot,
                scoped_store(
                    PostgresWorkflowExecution(url, registry), url, roles["worker"]
                ) as worker,
            ):
                await owner.save_revision(SCOPE, parse_definition(repeated(), registry))
                request = await bot.prepare(
                    SCOPE, "stock", 1, ["mailbox=shop", "limit=3"]
                )
                assert request and (await bot.admit(SCOPE, KEY, request)).created
                invoke = AsyncMock(
                    return_value=SkillResult(
                        Outcome.CHECKPOINTED, retry_after_seconds=0
                    )
                )
                engine = WorkflowEngine(
                    worker,
                    WorkerIdentity(SCOPE.actor, SCOPE.bot),
                    registry,
                    {
                        ("fixture.select", 1): StepHandler(
                            invoke, AsyncMock(return_value=True)
                        )
                    },
                )
                assert await engine.run_one(asyncio.Event())
                connection.exec_driver_sql(
                    "update workflow_runs set effective_parameters=jsonb_set(effective_parameters,'{limit}','2')"
                )
                connection.commit()
                assert await engine.run_one(asyncio.Event())
                invoke.assert_awaited_once()
                assert (
                    connection.exec_driver_sql(
                        "select safe_reason from workflow_runs"
                    ).scalar_one()
                    == "invalid_inputs"
                )

    asyncio.run(
        verify(),
        loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
    )
