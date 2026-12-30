import asyncio
from time import time

import pytest
from pydantic import JsonValue

from eshopi_agent.bot.task_confirmation import Confirmation, Origin
from eshopi_agent.bot.workflows import WorkflowCommands
from eshopi_agent.persistence.workflows.execution import StepCompletion
from eshopi_agent.persistence.workflows.schedules import PostgresWorkflowSchedules
from eshopi_agent.workflows.engine import StepHandler, WorkflowEngine
from eshopi_agent.workflows.skills import (
    ContractModel,
    Effect,
    EffectCheck,
    EffectEvidence,
    EvidenceKind,
    ExecutionContext,
    Outcome,
    RetryPolicy,
    SkillResult,
)
from tests.fixtures.credential_store import scoped_store
from tests.test_workflow_recovery import IDENTITY, allow, drive, workflow_case
from tests.test_workflow_run_repository import SCOPE

pytestmark = pytest.mark.postgres


@pytest.mark.parametrize(
    ("kind", "output", "status"),
    [
        (EvidenceKind.APPLIED, {"count": 4}, "running"),
        (EvidenceKind.APPLIED, {"count": "private-invalid-output"}, "failed"),
        (EvidenceKind.PROVED_NOT_APPLIED, None, "waiting_retry"),
        (EvidenceKind.UNKNOWN, None, "review_required"),
    ],
)
def test_read_only_reconciliation_controls_further_execution(
    kind: EvidenceKind, output: JsonValue, status: str
) -> None:
    async def verify() -> None:
        async with workflow_case() as case:
            dispatched: list[ExecutionContext] = []
            checks: list[EffectCheck] = []

            async def send(
                _inputs: ContractModel, ctx: ExecutionContext
            ) -> SkillResult:
                dispatched.append(ctx)
                return SkillResult(Outcome.UNCERTAIN)

            async def check(attempt: EffectCheck) -> EffectEvidence:
                checks.append(attempt)
                return EffectEvidence(
                    kind,
                    output,
                    "private-provider-ref" if kind is EvidenceKind.APPLIED else None,
                )

            engine = WorkflowEngine(
                case.worker,
                IDENTITY,
                case.registry,
                {
                    (case.skill.identifier, 1): StepHandler(
                        send, allow, verify_effect=check
                    )
                },
            )
            assert await engine.run_one(asyncio.Event())
            view = await case.bot.status(SCOPE, case.run)
            assert view is not None and view.status == status
            commands = WorkflowCommands(case.bot, Confirmation())
            presentation = await commands.command(
                Origin(SCOPE, "telegram:7:4:91", int(time())),
                f"/workflow_status {case.run}",
                91,
            )
            assert status in presentation.text
            assert "private-invalid-output" not in presentation.text
            assert "private-provider-ref" not in presentation.text
            assert len(dispatched) == len(checks) == 1
            assert checks[0].dispatch_token == dispatched[0].attempt_token
            if kind is EvidenceKind.APPLIED:
                assert (
                    case.connection.exec_driver_sql(
                        "SELECT provider_reference FROM workflow_step_attempts WHERE position=1"
                    ).scalar_one()
                    == "private-provider-ref"
                )
            if kind is EvidenceKind.UNKNOWN:
                assert not await engine.run_one(asyncio.Event())
                assert view.steps[1].status == "skipped"
            if kind is EvidenceKind.PROVED_NOT_APPLIED:
                assert not await engine.run_one(asyncio.Event())
                assert (
                    view.steps[0].status == "retry_wait"
                    and view.steps[1].status == "pending"
                )

    drive(verify())


@pytest.mark.parametrize("delay", [39, 700])
def test_provider_delay_and_retry_policy_are_bounded(delay: int) -> None:
    async def verify() -> None:
        async with workflow_case(policy=RetryPolicy(2, 600)) as case:
            result = StepCompletion(
                Outcome.TRANSIENT_NOT_APPLIED, retry_after_seconds=delay
            )
            first = await case.worker.claim(IDENTITY)
            assert (
                first and await case.worker.permit(first, case.skill, allow) is not None
            )
            assert await case.worker.finish(
                first, result, dispatched=True, skill=case.skill, domain_policy=allow
            )
            status = await case.bot.status(SCOPE, case.run)
            assert status is not None
            if delay == 700:
                assert status.status == "failed" and status.reason == "retry_exhausted"
                return
            assert status.status == "waiting_retry"
            assert (
                case.connection.exec_driver_sql(
                    "SELECT extract(epoch from (ready_at - workflow_step_attempts.finished_at)) "
                    "FROM workflow_step_runs JOIN workflow_step_attempts USING (run_id,position) WHERE position=1"
                ).scalar_one()
                >= delay
            )
            assert await case.worker.claim(IDENTITY) is None
            case.connection.exec_driver_sql(
                "UPDATE workflow_step_runs SET ready_at=clock_timestamp()-interval '1 second' WHERE status='retry_wait'"
            )
            case.connection.commit()
            second = await case.worker.claim(IDENTITY)
            assert second and second.context.attempt == 2
            assert await case.worker.permit(second, case.skill, allow) is not None
            assert await case.worker.finish(
                second, result, dispatched=True, skill=case.skill, domain_policy=allow
            )
            view = await case.bot.status(SCOPE, case.run)
            assert (
                view is not None
                and view.status == "failed"
                and view.reason == "retry_exhausted"
            )
            assert [attempt.outcome for attempt in view.steps[0].attempts] == [
                "temporary_failure"
            ] * 2

    drive(verify())


@pytest.mark.parametrize("effect", [Effect.SCOPED_READ, Effect.EXTERNAL_EFFECT])
def test_revocation_blocks_retry_before_any_invocation(effect: Effect) -> None:
    async def verify() -> None:
        async with workflow_case(scheduled=True, effect=effect) as case:
            first = await case.worker.claim(IDENTITY)
            assert (
                first and await case.worker.permit(first, case.skill, allow) is not None
            )
            assert await case.worker.finish(
                first,
                StepCompletion(Outcome.TRANSIENT_NOT_APPLIED),
                dispatched=effect is Effect.EXTERNAL_EFFECT,
                skill=case.skill,
                domain_policy=allow,
            )
            async with scoped_store(
                PostgresWorkflowSchedules(case.url, case.registry),
                case.url,
                case.roles["bot"],
            ) as schedules:
                grant = first.scheduled_grant
                assert grant and await schedules.revoke(
                    SCOPE, grant.task_id, grant.generation
                )
            case.connection.exec_driver_sql(
                "UPDATE workflow_step_runs SET ready_at=clock_timestamp()-interval '1 second' WHERE status='retry_wait'"
            )
            case.connection.commit()

            async def invoke(
                _inputs: ContractModel, _ctx: ExecutionContext
            ) -> SkillResult:
                pytest.fail("A revoked grant invoked the skill")

            engine = WorkflowEngine(
                case.worker,
                IDENTITY,
                case.registry,
                {
                    (case.skill.identifier, 1): StepHandler(invoke, allow),
                },
            )
            assert await engine.run_one(asyncio.Event())
            view = await case.bot.status(SCOPE, case.run)
            assert view is not None and view.status == "blocked"
            assert view.steps[0].attempts[-1].outcome == "blocked"

    drive(verify())


def test_expired_reconciliation_window_does_not_call_verifier_and_holds_generation() -> (
    None
):
    async def verify() -> None:
        async with workflow_case(scheduled=True) as case:
            dispatch = await case.worker.claim(IDENTITY)
            assert (
                dispatch
                and await case.worker.permit(dispatch, case.skill, allow) is not None
            )
            assert await case.worker.begin_reconciliation(dispatch)
            case.expire(window=True)

            async def invoke(
                _inputs: ContractModel, _ctx: ExecutionContext
            ) -> SkillResult:
                pytest.fail("An unresolved effect was resent")

            async def check(_attempt: EffectCheck) -> EffectEvidence:
                pytest.fail("An expired recovery window called the verifier")

            engine = WorkflowEngine(
                case.worker,
                IDENTITY,
                case.registry,
                {
                    (case.skill.identifier, 1): StepHandler(
                        invoke, allow, verify_effect=check
                    ),
                },
            )
            assert await engine.run_one(asyncio.Event())
            assert not await engine.run_one(asyncio.Event())
            view = await case.bot.status(SCOPE, case.run)
            assert view is not None and view.status == "review_required"
            assert case.connection.exec_driver_sql(
                "SELECT hold_reason, next_due_at FROM reminder_delivery_grants JOIN tasks ON tasks.id=task_id"
            ).one() == ("effect_unverified", None)
            assert (await case.bot.catalog(SCOPE))[0].revisions[0].held
            commands = WorkflowCommands(case.bot, Confirmation())
            listing = await commands.command(
                Origin(SCOPE, "telegram:7:4:92", int(time())), "/workflows", 92
            )
            assert "schedule held for review" in listing.text

    drive(verify())


def test_overdue_retry_window_cannot_submit_after_restart() -> None:
    async def verify() -> None:
        async with workflow_case() as case:
            dispatch = await case.worker.claim(IDENTITY)
            assert (
                dispatch
                and await case.worker.permit(dispatch, case.skill, allow) is not None
            )
            assert await case.worker.finish(
                dispatch,
                StepCompletion(Outcome.TRANSIENT_NOT_APPLIED),
                dispatched=True,
                skill=case.skill,
                domain_policy=allow,
            )
            case.connection.exec_driver_sql(
                "UPDATE workflow_step_attempts SET started_at=started_at-interval '601 seconds'"
            )
            case.connection.exec_driver_sql(
                "UPDATE workflow_step_runs SET ready_at=clock_timestamp()-interval '1 second' WHERE status='retry_wait'"
            )
            case.connection.commit()

            async def invoke(
                _inputs: ContractModel, _ctx: ExecutionContext
            ) -> SkillResult:
                pytest.fail("A delayed worker submitted a retry outside its window")

            engine = WorkflowEngine(
                case.worker,
                IDENTITY,
                case.registry,
                {
                    (case.skill.identifier, 1): StepHandler(invoke, allow),
                },
            )
            assert await engine.run_one(asyncio.Event())
            view = await case.bot.status(SCOPE, case.run)
            assert (
                view is not None
                and view.status == "failed"
                and view.reason == "retry_exhausted"
            )
            assert (
                case.connection.exec_driver_sql(
                    "SELECT count(*) FROM workflow_step_attempts WHERE intent_at IS NOT NULL"
                ).scalar_one()
                == 1
            )

    drive(verify())
