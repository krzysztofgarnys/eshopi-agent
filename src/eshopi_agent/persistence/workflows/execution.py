"""Worker-owned claims, dispatch intents and durable step checkpoints."""

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Literal, cast
from uuid import UUID, uuid4

from pydantic import JsonValue
from sqlalchemy import JSON, func, select
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.persistence.database import PostgresStore, database_now
from eshopi_agent.persistence.workflows.models import (
    WorkflowAttemptRow,
    WorkflowRevisionRow,
    WorkflowRunRow,
    WorkflowStepRow,
)
from eshopi_agent.persistence.workflows.schedules import (
    LockedWorkflowSchedule,
    lock_active_workflow_schedule,
)
from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.shared.tasks import StoreUnavailable
from eshopi_agent.worker.execution import (
    MAX_ATTEMPTS,
    OWNERSHIP_SECONDS,
    RETRY_WINDOW,
    SEND_SECONDS,
    WorkerIdentity,
    next_retry,
)
from eshopi_agent.workflows.parameters import pinned_permissions
from eshopi_agent.workflows.skills import (
    WORKFLOW_SKILLS,
    Authorization,
    Effect,
    EffectCheck,
    ExecutionContext,
    Outcome,
    ReportingWindow,
    Skill,
    SkillRegistry,
)

LOG = logging.getLogger(__name__)
EXECUTION_LEASE = timedelta(seconds=OWNERSHIP_SECONDS)
RECOVERY_LEASE = timedelta(seconds=2 * SEND_SECONDS)

type DomainPolicy = Callable[
    [AsyncSession, ExecutionContext, Authorization], Awaitable[bool]
]


@dataclass(frozen=True)
class ScheduledGrant:
    task_id: UUID
    generation: UUID
    revision_id: UUID


@dataclass(frozen=True)
class ClaimedStep:
    context: ExecutionContext
    position: int
    skill_id: str
    contract_version: int
    definition: dict[str, JsonValue] = field(repr=False)
    previous_outputs: dict[str, JsonValue] = field(repr=False)
    scheduled_grant: ScheduledGrant | None = None
    effective_parameters: dict[str, JsonValue] = field(default_factory=dict, repr=False)
    approved_targets: dict[str, JsonValue] = field(default_factory=dict, repr=False)
    format_version: int = 1
    sequence: tuple[tuple[str, str, int], ...] = ()


@dataclass(frozen=True)
class RecoveryClaim:
    context: ExecutionContext
    position: int
    skill_id: str
    contract_version: int
    dispatch_token: UUID
    intent_at: datetime
    reconcile_until: datetime
    verification_seconds: float
    scheduled_grant: ScheduledGrant | None

    def effect_check(self) -> EffectCheck:
        ctx = self.context
        return EffectCheck(
            ctx.scope,
            ctx.run_id,
            ctx.step_id,
            ctx.attempt,
            self.dispatch_token,
            self.intent_at,
        )


@dataclass(frozen=True)
class StepCompletion:
    outcome: Outcome
    reason: str | None = None
    output: JsonValue = field(default=None, repr=False)
    provider_reference: str | None = None
    retry_after_seconds: int | None = None

    @property
    def step_status(self) -> str:
        match self.outcome:
            case Outcome.SUCCEEDED:
                return "succeeded"
            case Outcome.BLOCKED:
                return "blocked"
            case Outcome.UNCERTAIN:
                return "review_required"
            case _:
                return "failed"

    @property
    def attempt_outcome(self) -> str:
        match self.outcome:
            case Outcome.TRANSIENT_NOT_APPLIED:
                return "temporary_failure"
            case Outcome.FAILED:
                return "permanent_failure"
            case _:
                return self.outcome.value


@dataclass(frozen=True)
class _Owned:
    run: WorkflowRunRow
    step: WorkflowStepRow
    attempt: WorkflowAttemptRow
    downstream: tuple[WorkflowStepRow, ...]
    now: datetime


class PostgresWorkflowExecution(PostgresStore):
    def __init__(self, url: URL, registry: SkillRegistry = WORKFLOW_SKILLS) -> None:
        super().__init__(url)
        self._registry = registry

    def _skill(self, step: WorkflowStepRow) -> Skill | None:
        try:
            return self._registry.resolve(step.skill_id, step.contract_version)
        except KeyError:
            return None

    async def claim(self, identity: WorkerIdentity) -> ClaimedStep | None:
        try:
            async with self._session.begin() as session:
                now = await database_now(session)
                ready = (
                    select(WorkflowStepRow.run_id)
                    .where(
                        WorkflowStepRow.run_id == WorkflowRunRow.id,
                        WorkflowStepRow.status.in_(("ready", "retry_wait")),
                        WorkflowStepRow.ready_at <= now,
                    )
                    .exists()
                )
                candidate = (
                    await session.execute(
                        select(
                            WorkflowRunRow,
                            WorkflowRevisionRow.definition,
                            WorkflowRevisionRow.format_version,
                        )
                        .join(
                            WorkflowRevisionRow,
                            WorkflowRevisionRow.id == WorkflowRunRow.revision_id,
                        )
                        .where(
                            WorkflowRunRow.trigger_kind.in_(("manual", "scheduled")),
                            WorkflowRunRow.actor_id == identity.actor,
                            WorkflowRunRow.chat_id == identity.actor,
                            WorkflowRunRow.bot_id == identity.bot,
                            WorkflowRunRow.status.in_(
                                ("queued", "running", "waiting_retry")
                            ),
                            ready,
                        )
                        .order_by(WorkflowRunRow.created_at, WorkflowRunRow.id)
                        .limit(1)
                        .with_for_update(skip_locked=True, of=WorkflowRunRow)
                    )
                ).one_or_none()
                if candidate is None:
                    return None
                run, definition, version = candidate
                steps = (
                    await session.scalars(
                        select(WorkflowStepRow)
                        .where(WorkflowStepRow.run_id == run.id)
                        .order_by(WorkflowStepRow.position)
                        .with_for_update()
                    )
                ).all()
                step = next(
                    (step for step in steps if step.status != "succeeded"), None
                )
                if (
                    step is None
                    or step.status not in {"ready", "retry_wait"}
                    or step.ready_at is None
                    or step.ready_at > now
                ):
                    return None
                now = await database_now(session)
                token = uuid4()
                descriptor = self._skill(step)
                deadline = now + (
                    timedelta(seconds=descriptor.turn.lease_seconds)
                    if descriptor and descriptor.turn
                    else EXECUTION_LEASE
                )
                run.status = "running"
                run.started_at = run.started_at or now
                run.updated_at = now
                step.status = "claimed"
                step.ready_at = None
                step.claim_token = token
                step.claim_until = deadline
                step.attempt_count += 1
                step.started_at = step.started_at or now
                step.updated_at = now
                session.add(
                    WorkflowAttemptRow(
                        run_id=run.id,
                        position=step.position,
                        number=step.attempt_count,
                        claim_token=token,
                        started_at=now,
                        outcome="in_progress",
                    )
                )
                context = ExecutionContext(
                    Scope(run.actor_id, run.chat_id, run.bot_id),
                    run.id,
                    step.step_id,
                    step.attempt_count,
                    token,
                    deadline,
                    pinned_permissions(run.approved_targets, step.step_id),
                    ReportingWindow.model_validate(
                        run.reporting_windows[step.step_id], strict=False
                    )
                    if step.step_id in run.reporting_windows
                    else None,
                )
                return ClaimedStep(
                    context,
                    step.position,
                    step.skill_id,
                    step.contract_version,
                    definition,
                    {
                        prior.step_id: prior.output
                        for prior in steps
                        if prior.position < step.position
                    },
                    _scheduled_grant(run),
                    run.effective_parameters,
                    run.approved_targets,
                    version,
                    tuple((s.step_id, s.skill_id, s.contract_version) for s in steps),
                )
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def permit(
        self, claim: ClaimedStep, skill: Skill, domain_policy: DomainPolicy | None
    ) -> float | None:
        intent_requested = False
        try:
            async with self._session.begin() as session:
                # Recurring authorization takes schedule locks before any run or step lock.
                current_grant = (
                    skill.authorization is None
                    or claim.scheduled_grant is None
                    or await _lock_current_schedule(session, claim) is not None
                )
                owned = await _lock_owned_step(session, claim, "claimed")
                if owned is None:
                    return None
                if (skill.identifier, skill.version) != (
                    claim.skill_id,
                    claim.contract_version,
                ):
                    await _settle(
                        session,
                        owned,
                        StepCompletion(Outcome.FAILED, "invalid_contract"),
                    )
                    return None
                if (
                    not current_grant
                    or not await self._permissions_current(
                        session, owned.run, claim.context
                    )
                    or not await _domain_access_allowed(
                        session, owned.run, claim.context, skill, domain_policy
                    )
                ):
                    await _settle(
                        session,
                        owned,
                        StepCompletion(Outcome.BLOCKED, "authorization_denied"),
                    )
                    return None
                if owned.attempt.number > 1 and not await _retry_can_start(
                    session, owned, skill
                ):
                    await _settle(
                        session,
                        owned,
                        StepCompletion(Outcome.FAILED, "retry_exhausted"),
                    )
                    return None
                now = await database_now(session)
                if now >= claim.context.deadline:
                    return None
                if skill.turn:
                    if self._skill(owned.step) != skill:
                        await _settle(
                            session,
                            owned,
                            StepCompletion(Outcome.BLOCKED, "invalid_contract"),
                        )
                        return None
                    return min(
                        float(skill.turn.work_seconds),
                        claim.context.remaining_work(now),
                    )
                if skill.effect is Effect.EXTERNAL_EFFECT:
                    owned.step.status = "dispatching"
                    owned.step.updated_at = now
                    owned.attempt.intent_at = now
                    intent_requested = True
                return min(
                    float(SEND_SECONDS), (claim.context.deadline - now).total_seconds()
                )
        except SQLAlchemyError:
            if intent_requested or skill.turn:
                return await self._verify_dispatch_intent(claim, skill, domain_policy)
            raise StoreUnavailable from None

    async def _permissions_current(
        self, session: AsyncSession, run: WorkflowRunRow, context: ExecutionContext
    ) -> bool:
        permissions = pinned_permissions(run.approved_targets, context.step_id)
        if permissions != context.approved_targets:
            return False
        resolver = self._registry.resolve_resource
        for permission in permissions:
            if (
                resolver is None
                or await resolver(
                    session, context.scope, permission.action, permission.alias, True
                )
                != permission.resource
            ):
                return False
        return True

    async def _verify_dispatch_intent(
        self, claim: ClaimedStep, skill: Skill, domain_policy: DomainPolicy | None
    ) -> float | None:
        try:
            async with self._session.begin() as session:
                if (
                    claim.scheduled_grant
                    and await _lock_current_schedule(session, claim) is None
                ):
                    return None
                owned = await _lock_owned_step(
                    session, claim, "claimed" if skill.turn else "dispatching"
                )
                if (
                    owned is None
                    or (owned.attempt.intent_at is None) != (skill.turn is not None)
                    or not await self._permissions_current(
                        session, owned.run, claim.context
                    )
                    or not await _domain_access_allowed(
                        session, owned.run, claim.context, skill, domain_policy
                    )
                ):
                    return None
                if owned.attempt.number > 1 and not await _retry_can_start(
                    session, owned, skill
                ):
                    return None
                now = await database_now(session)
                if skill.turn:
                    return min(
                        float(skill.turn.work_seconds),
                        claim.context.remaining_work(now),
                    )
                return min(
                    float(SEND_SECONDS),
                    (claim.context.deadline - now).total_seconds(),
                )
        except SQLAlchemyError:
            return None

    async def recover_expired(
        self, identity: WorkerIdentity
    ) -> RecoveryClaim | Literal[True] | None:
        """Recover at most one expired claim without creating a dispatch permit."""
        recovery = None
        reopened = None
        try:
            async with self._session.begin() as session:
                now = await database_now(session)
                expired = (
                    select(WorkflowStepRow.run_id)
                    .where(
                        WorkflowStepRow.run_id == WorkflowRunRow.id,
                        WorkflowStepRow.status.in_(
                            ("claimed", "dispatching", "reconciling")
                        ),
                        WorkflowStepRow.claim_until <= now,
                    )
                    .exists()
                )
                candidates = select(WorkflowRunRow).where(
                    WorkflowRunRow.actor_id == identity.actor,
                    WorkflowRunRow.chat_id == identity.actor,
                    WorkflowRunRow.bot_id == identity.bot,
                    WorkflowRunRow.status.in_(("running", "reconciling")),
                    expired,
                )
                # Take the schedule locks before the run lock. Recheck expiry after waiting.
                candidate = (
                    await session.execute(
                        candidates.with_only_columns(
                            WorkflowRunRow.id,
                            WorkflowRunRow.schedule_task_id,
                            WorkflowRunRow.grant_id,
                        )
                        .order_by(WorkflowRunRow.updated_at, WorkflowRunRow.id)
                        .limit(1)
                    )
                ).one_or_none()
                if candidate is None:
                    return None
                schedule = None
                if candidate.schedule_task_id and candidate.grant_id:
                    schedule = await lock_active_workflow_schedule(
                        session,
                        Scope(identity.actor, identity.actor, identity.bot),
                        candidate.schedule_task_id,
                        candidate.grant_id,
                    )
                run = await session.scalar(
                    candidates.where(WorkflowRunRow.id == candidate.id).with_for_update(
                        skip_locked=True
                    )
                )
                if run is None:
                    return None
                step = (
                    await session.execute(
                        select(WorkflowStepRow)
                        .where(
                            WorkflowStepRow.run_id == run.id,
                            WorkflowStepRow.status.in_(
                                ("claimed", "dispatching", "reconciling")
                            ),
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if step is None or step.claim_until is None:
                    return None
                attempt = await _lock_attempt(session, step)
                now = await database_now(session)
                if attempt is None or step.claim_until > now:
                    return None
                if (
                    step.status != "reconciling"
                    and attempt.claim_token != step.claim_token
                ):
                    return None
                if step.status == "claimed" and attempt.intent_at is None:
                    descriptor = self._skill(step)
                    if descriptor and descriptor.turn:
                        await _recover_item_turn(
                            session, run, step, attempt, descriptor, schedule
                        )
                        return True
                    attempt.outcome = "abandoned"
                    attempt.finished_at = now
                    step.status = "ready"
                    step.ready_at = step.updated_at = run.updated_at = now
                    step.claim_token = step.claim_until = None
                    reopened = (run.id, step.position)
                elif (
                    step.status in {"dispatching", "reconciling"}
                    and attempt.intent_at is not None
                ):
                    recovery = _take_recovery_claim(run, step, attempt, now)
            if reopened is not None:
                LOG.info(
                    "actor=%s run=%s position=%d operation=workflow_recover result=pre_intent_reclaimed",
                    identity.actor,
                    *reopened,
                )
                return True
            return recovery
        except SQLAlchemyError:
            if recovery is not None:
                return await self._verify_recovery_claim(recovery)
            raise StoreUnavailable from None

    async def begin_reconciliation(self, claim: ClaimedStep) -> RecoveryClaim | None:
        """Transfer an uncertain dispatch to a distinct recovery owner."""
        recovery = None
        try:
            async with self._session.begin() as session:
                owned = await _lock_owned_step(session, claim, "dispatching")
                if owned is None or owned.attempt.intent_at is None:
                    return None
                recovery = _take_recovery_claim(
                    owned.run, owned.step, owned.attempt, owned.now
                )
            return recovery
        except SQLAlchemyError:
            if recovery is not None:
                return await self._verify_recovery_claim(recovery)
            raise StoreUnavailable from None

    async def _verify_recovery_claim(
        self, claim: RecoveryClaim
    ) -> RecoveryClaim | None:
        try:
            async with self._session.begin() as session:
                owned = await _lock_owned_step(session, claim, "reconciling")
                if owned is None or owned.attempt.intent_at != claim.intent_at:
                    return None
                return replace(
                    claim,
                    verification_seconds=_verification_seconds(
                        min(claim.reconcile_until, claim.context.deadline), owned.now
                    ),
                )
        except SQLAlchemyError:
            return None

    async def finish(
        self,
        claim: ClaimedStep,
        result: StepCompletion,
        *,
        dispatched: bool = False,
        skill: Skill | None = None,
        domain_policy: DomainPolicy | None = None,
    ) -> bool:
        if result.outcome in {Outcome.UNCERTAIN, Outcome.CHECKPOINTED} and (
            not skill
            or not skill.turn
            or dispatched
            or skill != self._registry.resolve(claim.skill_id, claim.contract_version)
        ):
            return False
        return await self._finish(
            claim,
            result,
            "dispatching" if dispatched else "claimed",
            skill,
            domain_policy,
        )

    async def finish_reconciliation(
        self,
        claim: RecoveryClaim,
        result: StepCompletion,
        *,
        skill: Skill | None = None,
        domain_policy: DomainPolicy | None = None,
    ) -> bool:
        if claim.verification_seconds <= 0 and result.outcome is not Outcome.UNCERTAIN:
            return False
        return await self._finish(claim, result, "reconciling", skill, domain_policy)

    async def _finish(
        self,
        claim: ClaimedStep | RecoveryClaim,
        result: StepCompletion,
        status: str,
        skill: Skill | None,
        domain_policy: DomainPolicy | None,
    ) -> bool:
        completion = None
        try:
            async with self._session.begin() as session:
                schedule = None
                if result.outcome in {Outcome.TRANSIENT_NOT_APPLIED, Outcome.UNCERTAIN}:
                    schedule = await _lock_current_schedule(session, claim)
                owned = await _lock_owned_step(session, claim, status)
                if owned is None or (status != "claimed") != (
                    owned.attempt.intent_at is not None
                ):
                    return False
                if (
                    isinstance(claim, RecoveryClaim)
                    and claim.intent_at != owned.attempt.intent_at
                ):
                    return False
                retry_at = settled_at = None
                completion = result
                if result.outcome is Outcome.CHECKPOINTED:
                    delay = result.retry_after_seconds
                    if (
                        type(delay) is not int
                        or not 0 <= delay < RETRY_WINDOW.total_seconds()
                    ):
                        return False
                    if (
                        result.reason == "insufficient_time"
                        and skill
                        and owned.step.started_at
                        and (owned.now - owned.step.started_at).total_seconds()
                        >= min(
                            RETRY_WINDOW.total_seconds(),
                            skill.retry.max_elapsed_seconds,
                        )
                    ):
                        completion = StepCompletion(Outcome.FAILED, "retry_exhausted")
                    else:
                        retry_at = owned.now + timedelta(seconds=delay)
                if result.outcome is Outcome.TRANSIENT_NOT_APPLIED:
                    completion, retry_at, settled_at = await _retry_or_terminal(
                        session, claim, owned, result, skill, domain_policy, schedule
                    )
                saved = await _settle(
                    session, owned, completion, retry_at=retry_at, settled_at=settled_at
                )
                if (
                    saved
                    and schedule is not None
                    and completion.outcome is Outcome.UNCERTAIN
                ):
                    assert owned.run.finished_at is not None
                    schedule.hold_for_review(owned.run.finished_at, "effect_unverified")
                return saved
        except SQLAlchemyError:
            return completion is not None and await self._verify_finished_attempt(
                claim, completion
            )

    async def _verify_finished_attempt(
        self, claim: ClaimedStep | RecoveryClaim, result: StepCompletion
    ) -> bool:
        context = claim.context
        token = (
            claim.dispatch_token
            if isinstance(claim, RecoveryClaim)
            else context.attempt_token
        )
        try:
            async with self._session() as session:
                return (
                    await session.execute(
                        select(WorkflowAttemptRow.number)
                        .join(
                            WorkflowRunRow,
                            WorkflowRunRow.id == WorkflowAttemptRow.run_id,
                        )
                        .where(
                            WorkflowAttemptRow.run_id == context.run_id,
                            WorkflowAttemptRow.position == claim.position,
                            WorkflowAttemptRow.number == context.attempt,
                            WorkflowAttemptRow.claim_token == token,
                            WorkflowAttemptRow.outcome
                            == (
                                "blocked"
                                if isinstance(claim, ClaimedStep)
                                and result.outcome is Outcome.UNCERTAIN
                                else result.attempt_outcome
                            ),
                            WorkflowAttemptRow.provider_reference
                            == result.provider_reference,
                            WorkflowAttemptRow.finished_at.is_not(None),
                            WorkflowRunRow.actor_id == context.scope.actor,
                            WorkflowRunRow.chat_id == context.scope.chat,
                            WorkflowRunRow.bot_id == context.scope.bot,
                        )
                    )
                ).scalar_one_or_none() is not None
        except SQLAlchemyError:
            return False


async def _recover_item_turn(
    session: AsyncSession,
    run: WorkflowRunRow,
    step: WorkflowStepRow,
    attempt: WorkflowAttemptRow,
    skill: Skill,
    schedule: LockedWorkflowSchedule | None,
) -> None:
    """Settle an expired, locked parent only after checking its child intents."""
    assert step.claim_until is not None
    context = ExecutionContext(
        Scope(run.actor_id, run.chat_id, run.bot_id),
        run.id,
        step.step_id,
        attempt.number,
        attempt.claim_token,
        step.claim_until,
        pinned_permissions(run.approved_targets, step.step_id),
    )
    downstream = tuple(
        await session.scalars(
            select(WorkflowStepRow)
            .where(
                WorkflowStepRow.run_id == run.id, WorkflowStepRow.status == "pending"
            )
            .order_by(WorkflowStepRow.position)
            .with_for_update()
        )
    )
    evidence = (
        await skill.recover_items(session, context) if skill.recover_items else False
    )
    now = await database_now(session)
    owned = _Owned(run, step, attempt, downstream, now)
    if evidence is Outcome.CHECKPOINTED:
        result = StepCompletion(Outcome.CHECKPOINTED)
    elif evidence is True:
        # The expired lease already delayed the retry. Permission to resume
        # alone does not establish that the interrupted turn made progress.
        first, count = await _retry_history(session, owned)
        if (
            first is None
            or count >= min(MAX_ATTEMPTS, skill.retry.max_attempts)
            or (now - first).total_seconds()
            >= min(RETRY_WINDOW.total_seconds(), skill.retry.max_elapsed_seconds)
        ):
            _complete_step(
                owned,
                StepCompletion(Outcome.TRANSIENT_NOT_APPLIED, "retry_exhausted"),
                now,
            )
            return
        result = StepCompletion(Outcome.TRANSIENT_NOT_APPLIED)
    else:
        _complete_step(
            owned, StepCompletion(Outcome.UNCERTAIN, "effect_unverified"), now
        )
        if schedule is not None:
            schedule.hold_for_review(now, "effect_unverified")
        return
    _complete_step(owned, result, now, continuing=True)
    step.status = "ready"
    step.ready_at = now


def _scheduled_grant(run: WorkflowRunRow) -> ScheduledGrant | None:
    if run.trigger_kind == "manual":
        return None
    assert run.schedule_task_id is not None and run.grant_id is not None
    return ScheduledGrant(run.schedule_task_id, run.grant_id, run.revision_id)


async def _lock_current_schedule(
    session: AsyncSession, claim: ClaimedStep | RecoveryClaim
) -> LockedWorkflowSchedule | None:
    scheduled = claim.scheduled_grant
    if scheduled is None:
        return None
    schedule = await lock_active_workflow_schedule(
        session, claim.context.scope, scheduled.task_id, scheduled.generation
    )
    if schedule is None or schedule.binding.revision_id != scheduled.revision_id:
        return None
    return schedule


async def _retry_or_terminal(
    session: AsyncSession,
    claim: ClaimedStep | RecoveryClaim,
    owned: _Owned,
    result: StepCompletion,
    skill: Skill | None,
    domain_policy: DomainPolicy | None,
    schedule: LockedWorkflowSchedule | None,
) -> tuple[StepCompletion, datetime | None, datetime | None]:
    if skill is None or (skill.identifier, skill.version) != (
        claim.skill_id,
        claim.contract_version,
    ):
        return replace(result, reason="invalid_contract"), None, None
    if skill.authorization is not None and (
        (claim.scheduled_grant is not None and schedule is None)
        or not await _domain_access_allowed(
            session, owned.run, claim.context, skill, domain_policy
        )
    ):
        return StepCompletion(Outcome.BLOCKED, "authorization_denied"), None, None

    first, count = await _retry_history(session, owned)
    delay = result.retry_after_seconds if result.retry_after_seconds is not None else 0
    if (
        first is None
        or count >= skill.retry.max_attempts
        or type(delay) is not int
        or not 0
        <= delay
        < min(RETRY_WINDOW.total_seconds(), skill.retry.max_elapsed_seconds)
    ):
        return replace(result, reason="retry_exhausted"), None, None
    now = await database_now(session)
    ready = next_retry(first, now, count, timedelta(seconds=delay))
    if (
        ready is None
        or (ready - first).total_seconds() >= skill.retry.max_elapsed_seconds
    ):
        return replace(result, reason="retry_exhausted"), None, None
    return replace(result, reason=None), ready, now


async def _retry_history(
    session: AsyncSession, owned: _Owned
) -> tuple[datetime | None, int]:
    # An abandoned pre-intent lease never used an external submission or retry allowance.
    first, count = (
        await session.execute(
            select(func.min(WorkflowAttemptRow.started_at), func.count()).where(
                WorkflowAttemptRow.run_id == owned.run.id,
                WorkflowAttemptRow.position == owned.step.position,
                WorkflowAttemptRow.outcome.not_in(("abandoned", "checkpointed")),
            )
        )
    ).one()
    return first, count


async def _retry_can_start(session: AsyncSession, owned: _Owned, skill: Skill) -> bool:
    first, count = await _retry_history(session, owned)
    if count == 1:
        return True
    if first is None or count > min(MAX_ATTEMPTS, skill.retry.max_attempts):
        return False
    now = await database_now(session)
    return (now - first).total_seconds() < min(
        RETRY_WINDOW.total_seconds(), skill.retry.max_elapsed_seconds
    )


async def _domain_access_allowed(
    session: AsyncSession,
    run: WorkflowRunRow,
    context: ExecutionContext,
    skill: Skill,
    domain_policy: DomainPolicy | None,
) -> bool:
    authorization = skill.authorization
    if authorization is None:
        return True
    for required in skill.authorizations:
        expected = {
            "action": required.action,
            "target": required.target,
            "effect": skill.effect.value,
        }
        if (
            domain_policy is None
            or expected not in run.approved_actions
            or not await domain_policy(session, context, required)
        ):
            return False
    return True


def _verification_seconds(until: datetime, now: datetime) -> float:
    return max(0.0, min(float(SEND_SECONDS), (until - now).total_seconds()))


def _take_recovery_claim(
    run: WorkflowRunRow,
    step: WorkflowStepRow,
    attempt: WorkflowAttemptRow,
    now: datetime,
) -> RecoveryClaim:
    intent = attempt.intent_at
    assert intent is not None
    step.reconcile_until = step.reconcile_until or now + EXECUTION_LEASE
    step.claim_token = uuid4()
    step.claim_until = now + RECOVERY_LEASE
    step.status = run.status = "reconciling"
    step.updated_at = run.updated_at = now
    context = ExecutionContext(
        Scope(run.actor_id, run.chat_id, run.bot_id),
        run.id,
        step.step_id,
        attempt.number,
        step.claim_token,
        step.claim_until,
    )
    return RecoveryClaim(
        context,
        step.position,
        step.skill_id,
        step.contract_version,
        attempt.claim_token,
        intent,
        step.reconcile_until,
        _verification_seconds(step.reconcile_until, now),
        _scheduled_grant(run),
    )


async def _lock_attempt(
    session: AsyncSession, step: WorkflowStepRow, token: UUID | None = None
) -> WorkflowAttemptRow | None:
    statement = select(WorkflowAttemptRow).where(
        WorkflowAttemptRow.run_id == step.run_id,
        WorkflowAttemptRow.position == step.position,
        WorkflowAttemptRow.number == step.attempt_count,
        WorkflowAttemptRow.outcome == "in_progress",
    )
    if token is not None:
        statement = statement.where(WorkflowAttemptRow.claim_token == token)
    return (await session.execute(statement.with_for_update())).scalar_one_or_none()


async def _lock_owned_step(
    session: AsyncSession, claim: ClaimedStep | RecoveryClaim, status: str
) -> _Owned | None:
    context = claim.context
    run = (
        await session.execute(
            select(WorkflowRunRow)
            .where(
                WorkflowRunRow.id == context.run_id,
                WorkflowRunRow.trigger_kind
                == ("manual" if claim.scheduled_grant is None else "scheduled"),
                WorkflowRunRow.status
                == ("reconciling" if status == "reconciling" else "running"),
                WorkflowRunRow.actor_id == context.scope.actor,
                WorkflowRunRow.chat_id == context.scope.chat,
                WorkflowRunRow.bot_id == context.scope.bot,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if run is None:
        return None
    scheduled = claim.scheduled_grant
    if scheduled is not None and (
        run.schedule_task_id,
        run.grant_id,
        run.revision_id,
    ) != (scheduled.task_id, scheduled.generation, scheduled.revision_id):
        return None
    step = (
        await session.execute(
            select(WorkflowStepRow)
            .where(
                WorkflowStepRow.run_id == run.id,
                WorkflowStepRow.position == claim.position,
                WorkflowStepRow.status == status,
                WorkflowStepRow.claim_token == context.attempt_token,
                WorkflowStepRow.claim_until == context.deadline,
                WorkflowStepRow.step_id == context.step_id,
                WorkflowStepRow.attempt_count == context.attempt,
                WorkflowStepRow.skill_id == claim.skill_id,
                WorkflowStepRow.contract_version == claim.contract_version,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if step is None:
        return None
    downstream = tuple(
        await session.scalars(
            select(WorkflowStepRow)
            .where(
                WorkflowStepRow.run_id == run.id,
                WorkflowStepRow.position > step.position,
                WorkflowStepRow.status == "pending",
            )
            .order_by(WorkflowStepRow.position)
            .with_for_update()
        )
    )
    token = (
        claim.dispatch_token
        if isinstance(claim, RecoveryClaim)
        else context.attempt_token
    )
    if (
        isinstance(claim, RecoveryClaim)
        and step.reconcile_until != claim.reconcile_until
    ):
        return None
    attempt = await _lock_attempt(session, step, token)
    now = await database_now(session)
    if attempt is None or now >= context.deadline:
        return None
    return _Owned(run, step, attempt, downstream, now)


async def _settle(
    session: AsyncSession,
    owned: _Owned,
    result: StepCompletion,
    *,
    retry_at: datetime | None = None,
    settled_at: datetime | None = None,
) -> bool:
    run, step = owned.run, owned.step
    downstream = owned.downstream
    now = settled_at if settled_at is not None else await database_now(session)
    if step.claim_until is None or now >= step.claim_until:
        return False
    _complete_step(owned, result, now, continuing=retry_at is not None)
    if retry_at is not None:
        if result.outcome is Outcome.CHECKPOINTED:
            step.status = "ready"
            step.ready_at = retry_at
            return True
        step.status = "retry_wait"
        step.ready_at = retry_at
        run.status = "waiting_retry"
        return True
    if result.outcome is Outcome.SUCCEEDED:
        step.output = (
            result.output if result.output is not None else cast(JsonValue, JSON.NULL)
        )
        if downstream:
            # Release the unique active-step slot before making its successor ready.
            await session.flush()
            successor = downstream[0]
            run.status = "running"
            successor.status = "ready"
            successor.ready_at = successor.updated_at = now
            return True
    return True


def _complete_step(
    owned: _Owned, result: StepCompletion, now: datetime, *, continuing: bool = False
) -> None:
    run, step, attempt = owned.run, owned.step, owned.attempt
    step.claim_token = step.claim_until = step.reconcile_until = None
    step.updated_at = run.updated_at = now
    # Child intents belong to the adapter. The parent has no dispatch to mark uncertain.
    attempt.outcome = (
        "blocked"
        if result.outcome is Outcome.UNCERTAIN and attempt.intent_at is None
        else result.attempt_outcome
    )
    attempt.finished_at = now
    attempt.provider_reference = result.provider_reference
    if continuing:
        return
    step.status = result.step_status
    step.safe_reason = result.reason
    step.finished_at = now
    if result.outcome is Outcome.SUCCEEDED and owned.downstream:
        return
    for skipped in owned.downstream:
        skipped.status = "skipped"
        skipped.safe_reason = "predecessor_unsuccessful"
        skipped.finished_at = skipped.updated_at = now
    run.status = step.status
    run.finished_at = now
    run.safe_reason = result.reason
