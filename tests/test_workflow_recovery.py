import asyncio
import sys
from collections.abc import AsyncIterator, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import Any, Literal
from uuid import UUID

import pytest
from sqlalchemy.engine import URL, Connection
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.persistence.tasks.scheduling import PostgresScheduledStore
from eshopi_agent.persistence.workflows import schedules as schedule_store
from eshopi_agent.persistence.workflows.definitions import PostgresWorkflowDefinitions
from eshopi_agent.persistence.workflows.execution import (
    PostgresWorkflowExecution,
    RecoveryClaim,
    StepCompletion,
)
from eshopi_agent.persistence.workflows.runs import PostgresWorkflowRuns
from eshopi_agent.persistence.workflows.schedules import PostgresWorkflowSchedules
from eshopi_agent.worker.execution import WorkerIdentity
from eshopi_agent.workflows.definitions import parse_definition
from eshopi_agent.workflows.engine import StepHandler, WorkflowEngine
from eshopi_agent.workflows.schedule import SCHEDULE_WORKFLOW, parse_cadence
from eshopi_agent.workflows.skills import (
    DELIVERY_RETRY,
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
from tests.test_workflow_execution import DEFINITION, Count, StockInput
from tests.test_workflow_run_repository import KEY, SCOPE

IDENTITY = WorkerIdentity(SCOPE.actor, SCOPE.bot)
pytestmark = pytest.mark.postgres


@dataclass(frozen=True)
class Case:
    url: URL
    connection: Connection
    roles: dict[str, str]
    bot: PostgresWorkflowRuns
    worker: PostgresWorkflowExecution
    registry: SkillRegistry
    skill: Skill
    run: UUID

    def expire(self, *, window: bool = False) -> None:
        assignments = "claim_until=clock_timestamp()-interval '1 second'"
        if window:
            assignments += ", reconcile_until=clock_timestamp()-interval '1 second'"
        self.connection.exec_driver_sql(
            f"UPDATE workflow_step_runs SET {assignments} WHERE run_id=%s AND position=1",
            (self.run,),
        )
        self.connection.commit()


async def allow(
    _session: AsyncSession, ctx: ExecutionContext, required: Authorization
) -> bool:
    return ctx.scope == SCOPE and required.action == "stock_access"


@asynccontextmanager
async def workflow_case(
    *,
    scheduled: bool = False,
    effect: Effect = Effect.EXTERNAL_EFFECT,
    policy: RetryPolicy = DELIVERY_RETRY,
) -> AsyncIterator[Case]:
    skill = Skill(
        "fixture.stock_count",
        1,
        "Stock",
        StockInput,
        Count,
        effect,
        Authorization("stock_access", "deployment_scope"),
        policy,
    )
    successor = Skill(
        "fixture.stock_result",
        1,
        "Record",
        Count,
        Count,
        Effect.PURE,
        None,
        RetryPolicy(1, 5),
    )
    registry = SkillRegistry((skill, successor))
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):
        async with scoped_store(PostgresWorkflowDefinitions(url), url) as owner:
            await owner.save_revision(SCOPE, parse_definition(DEFINITION, registry))
        async with (
            scoped_store(PostgresWorkflowRuns(url, registry), url, roles["bot"]) as bot,
            scoped_store(
                PostgresWorkflowExecution(url), url, roles["worker"]
            ) as worker,
        ):
            if scheduled:
                async with (
                    scoped_store(
                        PostgresWorkflowSchedules(url, registry), url, roles["bot"]
                    ) as schedules,
                    scoped_store(
                        PostgresScheduledStore(url, workflow_skills=registry),
                        url,
                        roles["worker"],
                    ) as scheduler,
                ):
                    preview = await schedules.prepare_schedule(
                        SCOPE, "stock-check", 1, parse_cadence("interval 10")
                    )
                    assert (
                        preview
                        and await schedules.apply(
                            SCOPE, KEY, SCHEDULE_WORKFLOW, preview
                        )
                        == "saved"
                    )
                    connection.exec_driver_sql(
                        "UPDATE tasks SET next_due_at=clock_timestamp()"
                    )
                    connection.commit()
                    assert await scheduler.materialize(IDENTITY) == 1
                    occurrence = await scheduler.claim(IDENTITY)
                    assert occurrence is not None
                    run = await scheduler.handoff_workflow(occurrence, IDENTITY)
            else:
                start = await bot.prepare(SCOPE, "stock-check", 1)
                assert start is not None
                run = (await bot.admit(SCOPE, KEY, start)).run_id
            assert run is not None
            yield Case(url, connection, roles, bot, worker, registry, skill, run)


def drive(test: Coroutine[Any, Any, None]) -> None:
    asyncio.run(
        test,
        loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
    )


def test_restart_reclaims_only_pre_intent_work_and_continues_durable_checkpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def verify() -> None:
        async with workflow_case() as case:
            claim = await case.worker.claim(IDENTITY)
            assert claim is not None
            original = case.worker._session.begin

            @asynccontextmanager
            async def rollback_intent() -> AsyncIterator[AsyncSession]:
                async with original() as session:
                    yield session
                    raise OperationalError("commit", None, OSError("test rollback"))

            with monkeypatch.context() as patch:
                patch.setattr(case.worker._session, "begin", rollback_intent)
                assert await case.worker.permit(claim, case.skill, allow) is None
            case.expire()
            sent: list[str] = []
            async with scoped_store(
                PostgresWorkflowExecution(case.url), case.url, case.roles["worker"]
            ) as restarted:
                assert (
                    await restarted.recover_expired(
                        WorkerIdentity(SCOPE.actor, SCOPE.bot + 1)
                    )
                    is None
                )
                assert await restarted.recover_expired(IDENTITY) is True
                assert not await case.worker.finish(
                    claim, StepCompletion(Outcome.FAILED, "invalid_inputs")
                )
                current = await restarted.claim(IDENTITY)
                assert current is not None and current.context.attempt == 2
                assert await restarted.permit(current, case.skill, allow) is not None
                sent.append("one notification")

                @asynccontextmanager
                async def lost_finish_ack() -> AsyncIterator[AsyncSession]:
                    async with begin() as session:
                        yield session
                    raise OperationalError(
                        "commit", None, OSError("test lost acknowledgment")
                    )

                begin = restarted._session.begin
                with monkeypatch.context() as patch:
                    patch.setattr(restarted._session, "begin", lost_finish_ack)
                    assert await restarted.finish(
                        current,
                        StepCompletion(
                            Outcome.SUCCEEDED,
                            output={"count": 4},
                            provider_reference="71",
                        ),
                        dispatched=True,
                    )
            async with scoped_store(
                PostgresWorkflowExecution(case.url), case.url, case.roles["worker"]
            ) as worker:

                async def successor(
                    inputs: ContractModel, _ctx: ExecutionContext
                ) -> SkillResult:
                    assert isinstance(inputs, Count) and inputs.count == 4
                    return SkillResult(Outcome.SUCCEEDED, {"count": inputs.count})

                engine = WorkflowEngine(
                    worker,
                    IDENTITY,
                    case.registry,
                    {
                        ("fixture.stock_result", 1): StepHandler(successor),
                    },
                )
                assert await engine.run_one(asyncio.Event())
                assert not await engine.run_one(asyncio.Event())
            status = await case.bot.status(SCOPE, case.run)
            assert status is not None and status.status == "succeeded"
            assert [attempt.outcome for attempt in status.steps[0].attempts] == [
                "abandoned",
                "succeeded",
            ]
            assert sent == ["one notification"]

    drive(verify())


def test_expired_dispatch_recovery_is_fenced_across_takeovers() -> None:
    async def verify() -> None:
        async with workflow_case() as case:
            original = await case.worker.claim(IDENTITY)
            assert original is not None
            assert await case.worker.permit(original, case.skill, allow) is not None
            case.expire()
            async with scoped_store(
                PostgresWorkflowExecution(case.url), case.url, case.roles["worker"]
            ) as restarted:
                claims = await asyncio.gather(
                    case.worker.recover_expired(IDENTITY),
                    restarted.recover_expired(IDENTITY),
                )
                assert claims.count(None) == 1
                first = next(
                    claim for claim in claims if isinstance(claim, RecoveryClaim)
                )
                assert first.dispatch_token == original.context.attempt_token
                assert first.context.attempt_token != first.dispatch_token
                assert first.context.attempt == original.context.attempt
                assert await restarted.claim(IDENTITY) is None
                assert not await case.worker.finish(
                    original,
                    StepCompletion(Outcome.SUCCEEDED, output={"count": 3}),
                    dispatched=True,
                )
                assert (
                    await restarted.permit(
                        replace(original, context=first.context), case.skill, allow
                    )
                    is None
                )
                case.expire()
                second = await restarted.recover_expired(IDENTITY)
                assert isinstance(second, RecoveryClaim)
                assert second.context.attempt_token != first.context.attempt_token
                assert second.dispatch_token == first.dispatch_token
                assert second.reconcile_until == first.reconcile_until
                successful = StepCompletion(Outcome.SUCCEEDED, output={"count": 4})
                assert not await case.worker.finish_reconciliation(first, successful)
                assert await restarted.finish_reconciliation(second, successful)
                assert case.connection.exec_driver_sql(
                    "SELECT claim_token, outcome FROM workflow_step_attempts WHERE position=1"
                ).one() == (original.context.attempt_token, "succeeded")
                status = await case.bot.status(SCOPE, case.run)
                assert status is not None and status.steps[1].status == "ready"

    drive(verify())


def test_unresolved_old_generation_cannot_hold_a_rebound_schedule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def verify() -> None:
        async with workflow_case(scheduled=True) as case:
            claim = await case.worker.claim(IDENTITY)
            assert (
                claim and await case.worker.permit(claim, case.skill, allow) is not None
            )
            pending = await case.worker.begin_reconciliation(claim)
            assert pending is not None
            async with scoped_store(
                PostgresWorkflowSchedules(case.url, case.registry),
                case.url,
                case.roles["bot"],
            ) as schedules:
                preview = await schedules.prepare_schedule(
                    SCOPE, "stock-check", 1, parse_cadence("interval 15")
                )
                assert preview is not None
                entered, release = asyncio.Event(), asyncio.Event()
                enable = schedule_store._enable

                async def pause_before_rebind(*args: Any) -> Any:
                    entered.set()
                    await release.wait()
                    return await enable(*args)

                with monkeypatch.context() as patch:
                    patch.setattr(schedule_store, "_enable", pause_before_rebind)
                    async with asyncio.TaskGroup() as group:
                        rebinding = group.create_task(
                            schedules.apply(
                                SCOPE, "telegram:7:4:55", SCHEDULE_WORKFLOW, preview
                            )
                        )
                        await asyncio.wait_for(entered.wait(), 5)
                        finishing = group.create_task(
                            case.worker.finish_reconciliation(
                                pending,
                                StepCompletion(Outcome.UNCERTAIN, "effect_unverified"),
                            )
                        )
                        await asyncio.sleep(0)
                        release.set()
                    assert rebinding.result() == "saved" and finishing.result()
            assert case.connection.exec_driver_sql(
                "SELECT held_at, next_due_at IS NOT NULL FROM reminder_delivery_grants JOIN tasks ON tasks.id=task_id"
            ).one() == (None, True)
            view = await case.bot.status(SCOPE, case.run)
            assert view is not None and view.status == "review_required"

    drive(verify())


@pytest.mark.parametrize("lease", [30, 45])
def test_item_turn_expiry_checks_child_evidence_and_fences_old_owner(
    lease: int,
) -> None:
    from datetime import timedelta
    from unittest.mock import AsyncMock

    from tests.fixtures.workflow_v2 import SOURCE, Catalog

    async def verify() -> None:
        catalog = Catalog(SCOPE, lease)
        recovery = AsyncMock(side_effect=[True, False])
        selector, consumer = catalog.registry.descriptors
        registry = SkillRegistry(
            (replace(selector, recover_items=recovery), consumer),
            resolve_resource=catalog.resolve,
        )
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
                await owner.save_revision(SCOPE, parse_definition(SOURCE, registry))
                request = await bot.prepare(SCOPE, "stock", 1, ["mailbox=shop"])
                assert request
                run = (await bot.admit(SCOPE, KEY, request)).run_id
                assert run
                for attempt in (1, 2):
                    claim = await worker.claim(IDENTITY)
                    assert claim and claim.context.attempt == attempt
                    assert claim.effective_parameters == {"mailbox": "shop", "limit": 2}
                    budget = await worker.permit(
                        claim, registry.descriptors[0], AsyncMock(return_value=True)
                    )
                    assert budget and lease - 7 < budget <= lease - 5
                    now = claim.context.deadline - timedelta(seconds=lease)
                    assert (
                        claim.context.remaining_work(
                            now, now + timedelta(seconds=10), elapsed=1
                        )
                        == 4
                    )
                    connection.exec_driver_sql(
                        "UPDATE workflow_step_runs SET claim_until=clock_timestamp()-interval '1 second' WHERE status='claimed'"
                    )
                    connection.commit()
                    assert await worker.recover_expired(IDENTITY)
                    assert not await worker.finish(
                        claim,
                        StepCompletion(Outcome.SUCCEEDED, output={"batch": "late"}),
                    )
                assert recovery.await_count == 2
                status = await bot.status(SCOPE, run)
                assert status and status.status == "review_required"

    drive(verify())


@pytest.mark.parametrize("lost_ack", [True, False])
def test_external_permit_rechecks_inherited_resource_after_pure_transform(
    monkeypatch: pytest.MonkeyPatch, lost_ack: bool
) -> None:
    from unittest.mock import AsyncMock

    from tests.fixtures.workflow_v2 import SOURCE, Batch, Catalog

    catalog = Catalog(SCOPE)
    send = Skill(
        "fixture.send",
        1,
        "Send",
        Batch,
        Batch,
        Effect.EXTERNAL_EFFECT,
        Authorization("send", "private_chat"),
        DELIVERY_RETRY,
    )
    registry = SkillRegistry(
        (*catalog.registry.descriptors, send), resolve_resource=catalog.resolve
    )
    source = (
        SOURCE
        + b"""  - id: send
    skill: fixture.send
    contract_version: 1
    inputs: {batch: {from: {step: consume, path: [batch]}}}
"""
    )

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
                await owner.save_revision(SCOPE, parse_definition(source, registry))
                request = await bot.prepare(SCOPE, "stock", 1, ["mailbox=shop"])
                assert (
                    request
                    and request.approved_targets["send"]
                    == request.approved_targets["select"]
                )
                assert (await bot.admit(SCOPE, KEY, request)).created
                for _ in range(2):
                    claim = await worker.claim(IDENTITY)
                    assert claim
                    assert await worker.finish(
                        claim,
                        StepCompletion(Outcome.SUCCEEDED, output={"batch": "sample"}),
                    )
                claim = await worker.claim(IDENTITY)
                assert claim and claim.context.step_id == "send"
                original = worker._session.begin

                @asynccontextmanager
                async def lost() -> AsyncIterator[AsyncSession]:
                    async with original() as session:
                        yield session
                    if catalog.entries.pop("shop", None):
                        raise OperationalError("commit", None, OSError())

                with monkeypatch.context() as patch:
                    if lost_ack:
                        patch.setattr(worker._session, "begin", lost)
                    else:
                        del catalog.entries["shop"]
                    assert (
                        await worker.permit(claim, send, AsyncMock(return_value=True))
                        is None
                    )
                assert connection.exec_driver_sql(
                    "select count(*) from workflow_step_attempts where intent_at is not null"
                ).scalar_one() == int(lost_ack)

    drive(verify())


def test_short_turn_yields_then_restart_publishes_committed_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    from eshopi_agent.workflows import engine as runtime
    from eshopi_agent.workflows.skills import Turn
    from tests.fixtures.workflow_v2 import SOURCE, Catalog

    async def verify() -> None:
        catalog = Catalog(SCOPE)
        descriptor, consumer = catalog.registry.descriptors
        recover = AsyncMock(return_value=True)
        registry = SkillRegistry(
            (
                replace(descriptor, turn=Turn(45, 40, 35), recover_items=recover),
                consumer,
            ),
            resolve_resource=catalog.resolve,
        )
        with (
            isolated_database() as (url, connection, _),
            restricted_roles(connection) as roles,
        ):
            async with (
                scoped_store(PostgresWorkflowDefinitions(url), url) as owner,
                scoped_store(
                    PostgresWorkflowRuns(url, registry), url, roles["bot"]
                ) as bot,
            ):
                await owner.save_revision(SCOPE, parse_definition(SOURCE, registry))
                request = await bot.prepare(SCOPE, "stock", 1, ["mailbox=shop"])
                assert request and (await bot.admit(SCOPE, KEY, request)).created
            calls = []

            async def submit(
                inputs: ContractModel, ctx: ExecutionContext
            ) -> SkillResult:
                progress = connection.exec_driver_sql(
                    "SELECT processing_counts FROM workflow_step_runs WHERE position=1"
                ).scalar_one()
                if not progress:
                    calls.append(ctx.attempt)
                    connection.exec_driver_sql(
                        "UPDATE workflow_step_runs SET processing_counts=jsonb_build_object('done',1) WHERE position=1"
                    )
                    connection.commit()
                    raise TimeoutError
                assert progress == {"done": 1}
                return SkillResult(Outcome.SUCCEEDED, {"batch": "reconstructed"})

            handlers = {
                ("fixture.select", 1): StepHandler(submit, AsyncMock(return_value=True))
            }
            for turn in range(4):
                async with scoped_store(
                    PostgresWorkflowExecution(url, registry), url, roles["worker"]
                ) as worker:
                    engine = WorkflowEngine(worker, IDENTITY, registry, handlers)
                    if turn == 0:
                        with monkeypatch.context() as patch:
                            patch.setattr(
                                runtime, "monotonic", iter([0.0, 0.0, 6.0]).__next__
                            )
                            assert await engine.run_one(asyncio.Event())
                        assert not calls
                        connection.exec_driver_sql(
                            "UPDATE workflow_step_runs SET ready_at=clock_timestamp() WHERE status='ready'"
                        )
                        connection.commit()
                    else:
                        assert await engine.run_one(asyncio.Event())
                    if turn == 1:
                        connection.exec_driver_sql(
                            "UPDATE workflow_step_runs SET claim_until=clock_timestamp()-interval '1 second' WHERE status='claimed'"
                        )
                        connection.commit()
            assert calls == [2] and recover.await_count == 1
            assert connection.exec_driver_sql(
                "SELECT status FROM workflow_step_runs ORDER BY position"
            ).scalars().all() == ["succeeded", "ready"]
            assert connection.exec_driver_sql(
                "SELECT output FROM workflow_step_runs WHERE position=1"
            ).scalar_one() == {"batch": "reconstructed"}

    drive(verify())


@pytest.mark.parametrize("failure", [RuntimeError, TimeoutError])
@pytest.mark.parametrize("safe", [True, False])
def test_item_handler_failure_requires_reconciliation_and_a_bounded_retry(
    failure: type[Exception], safe: bool
) -> None:
    from unittest.mock import AsyncMock

    from tests.fixtures.workflow_v2 import SOURCE, Catalog

    async def verify() -> None:
        catalog = Catalog(SCOPE)
        descriptor, consumer = catalog.registry.descriptors
        recover = AsyncMock(return_value=safe)
        invoke = AsyncMock(side_effect=failure())
        registry = SkillRegistry(
            (replace(descriptor, recover_items=recover), consumer),
            resolve_resource=catalog.resolve,
        )
        with isolated_database() as (url, c, _), restricted_roles(c) as roles:
            async with (
                scoped_store(PostgresWorkflowDefinitions(url), url) as owner,
                scoped_store(
                    PostgresWorkflowRuns(url, registry), url, roles["bot"]
                ) as bot,
            ):
                await owner.save_revision(SCOPE, parse_definition(SOURCE, registry))
                request = await bot.prepare(SCOPE, "stock", 1, ["mailbox=shop"])
                assert request
                run = (await bot.admit(SCOPE, KEY, request)).run_id
                assert run
                for _ in range(descriptor.retry.max_attempts if safe else 1):
                    async with scoped_store(
                        PostgresWorkflowExecution(url, registry), url, roles["worker"]
                    ) as worker:
                        engine = WorkflowEngine(
                            worker,
                            IDENTITY,
                            registry,
                            {
                                ("fixture.select", 1): StepHandler(
                                    invoke, AsyncMock(return_value=True)
                                )
                            },
                        )
                        assert await engine.run_one(asyncio.Event())
                        assert not await engine.run_one(asyncio.Event())
                        c.exec_driver_sql(
                            "UPDATE workflow_step_runs SET claim_until=clock_timestamp()-interval '1 second' WHERE status='claimed'"
                        )
                        c.commit()
                        assert await worker.recover_expired(IDENTITY)
                status = await bot.status(SCOPE, run)
                assert status and status.status == (
                    "failed" if safe else "review_required"
                )
                assert status.reason == (
                    "retry_exhausted" if safe else "effect_unverified"
                )
                assert status.steps[1].status == "skipped"
                assert invoke.await_count == recover.await_count == (2 if safe else 1)
                assert all(a.finished_at for a in status.steps[0].attempts)
                async with scoped_store(
                    PostgresWorkflowExecution(url, registry), url, roles["worker"]
                ) as restarted:
                    assert await restarted.claim(IDENTITY) is None

    drive(verify())


def test_verified_item_progress_survives_more_turns_than_retry_limit() -> None:
    from unittest.mock import AsyncMock

    from tests.fixtures.workflow_v2 import SOURCE, Catalog

    async def verify() -> None:
        catalog = Catalog(SCOPE)
        descriptor, consumer = catalog.registry.descriptors
        with isolated_database() as (url, c, _), restricted_roles(c) as roles:

            async def recover(
                session: AsyncSession, context: ExecutionContext
            ) -> Literal[Outcome.CHECKPOINTED]:
                from sqlalchemy import text

                done = await session.scalar(
                    text(
                        "select processing_counts->>'done' from workflow_step_runs where run_id=:run and position=1"
                    ),
                    {"run": context.run_id},
                )
                assert done == str(context.attempt)
                return Outcome.CHECKPOINTED

            async def invoke(
                inputs: ContractModel, context: ExecutionContext
            ) -> SkillResult:
                if context.attempt <= 3:
                    c.exec_driver_sql(
                        "UPDATE workflow_step_runs SET processing_counts=jsonb_build_object('done',%s::int) WHERE position=1",
                        (context.attempt,),
                    )
                    c.commit()
                    raise TimeoutError
                return SkillResult(Outcome.SUCCEEDED, {"batch": "done"})

            registry = SkillRegistry(
                (replace(descriptor, recover_items=recover), consumer),
                resolve_resource=catalog.resolve,
            )
            async with (
                scoped_store(PostgresWorkflowDefinitions(url), url) as owner,
                scoped_store(
                    PostgresWorkflowRuns(url, registry), url, roles["bot"]
                ) as bot,
                scoped_store(
                    PostgresWorkflowExecution(url, registry), url, roles["worker"]
                ) as worker,
            ):
                await owner.save_revision(SCOPE, parse_definition(SOURCE, registry))
                request = await bot.prepare(SCOPE, "stock", 1, ["mailbox=shop"])
                assert request
                run = (await bot.admit(SCOPE, KEY, request)).run_id
                assert run
                engine = WorkflowEngine(
                    worker,
                    IDENTITY,
                    registry,
                    {
                        ("fixture.select", 1): StepHandler(
                            invoke, AsyncMock(return_value=True)
                        )
                    },
                )
                for _ in range(3):
                    assert await engine.run_one(asyncio.Event())
                    c.exec_driver_sql(
                        "UPDATE workflow_step_runs SET claim_until=clock_timestamp()-interval '1 second' WHERE status='claimed'"
                    )
                    c.commit()
                    assert await worker.recover_expired(IDENTITY)
                assert await engine.run_one(asyncio.Event())
                view = await bot.status(SCOPE, run)
                assert view and view.steps[1].status == "ready"
                assert [a.outcome for a in view.steps[0].attempts] == [
                    "checkpointed"
                ] * 3 + ["succeeded"]

    drive(verify())
