"""Run one sequential step from a pinned, persisted workflow revision."""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from time import monotonic

from eshopi_agent.persistence.workflows.execution import (
    ClaimedStep,
    DomainPolicy,
    PostgresWorkflowExecution,
    RecoveryClaim,
    StepCompletion,
)
from eshopi_agent.worker.execution import WorkerIdentity
from eshopi_agent.workflows.definitions import (
    validate_document,
    validate_safe_values,
)
from eshopi_agent.workflows.parameters import (
    approval_graph,
    approved_snapshot,
    bound_inputs,
    pinned_permissions,
)
from eshopi_agent.workflows.skills import (
    ContractModel,
    Effect,
    EffectCheck,
    EffectEvidence,
    EvidenceKind,
    ExecutionContext,
    Outcome,
    Skill,
    SkillRegistry,
    SkillResult,
)

LOG = logging.getLogger(__name__)
type Adapter = Callable[[ContractModel, ExecutionContext], Awaitable[SkillResult]]
type EffectVerifier = Callable[[EffectCheck], Awaitable[EffectEvidence]]


@dataclass(frozen=True)
class StepHandler:
    invoke: Adapter
    authorize: DomainPolicy | None = None
    preflight: Callable[[ContractModel], bool] | None = None
    verify_effect: EffectVerifier | None = None


def _resolve_inputs(
    claim: ClaimedStep, skill: Skill, registry: SkillRegistry
) -> ContractModel:
    definition = validate_document(claim.definition, registry, claim.format_version)
    if claim.sequence != tuple(
        (s.id, s.skill, s.contract_version) for s in definition.steps
    ):
        raise ValueError("Invalid stored steps")
    dependencies, _ = approval_graph(definition, registry, claim.effective_parameters)
    for identifier, keys in dependencies.items():
        if sorted(keys) != [
            (x.action, x.alias)
            for x in pinned_permissions(claim.approved_targets, identifier)
        ]:
            raise ValueError("Invalid permissions")
    steps = claim.approved_targets.get("$steps", claim.approved_targets)
    if (
        not isinstance(steps, dict)
        or approved_snapshot(definition, registry, steps) != claim.approved_targets
    ):
        raise ValueError("Invalid consent grants")
    step = definition.steps[claim.position - 1]
    if (step.id, step.skill, step.contract_version) != (
        claim.context.step_id,
        claim.skill_id,
        claim.contract_version,
    ) or set(claim.previous_outputs) != {
        prior.id for prior in definition.steps[: claim.position - 1]
    }:
        raise ValueError("Invalid pinned workflow sequence")
    for prior in definition.steps[: claim.position - 1]:
        registry.resolve(prior.skill, prior.contract_version).validate_output(
            claim.previous_outputs[prior.id]
        )
    inputs = bound_inputs(
        definition, claim.position, claim.effective_parameters, claim.previous_outputs
    )
    return skill.validate_input(inputs)


class WorkflowEngine:
    def __init__(
        self,
        store: PostgresWorkflowExecution,
        identity: WorkerIdentity,
        registry: SkillRegistry,
        handlers: Mapping[tuple[str, int], StepHandler],
        protected: tuple[str, ...] = (),
    ) -> None:
        self._store = store
        self._identity = identity
        self._registry = registry
        self._handlers = handlers
        self._protected = protected

    async def run_one(self, stop: asyncio.Event) -> bool:
        if stop.is_set():
            return False
        recovery_started = monotonic()
        recovered = await self._store.recover_expired(self._identity)
        if isinstance(recovered, RecoveryClaim):
            await self._reconcile(recovered, recovery_started, stop)
            return True
        if recovered is True or stop.is_set():
            return True
        claim = await self._store.claim(self._identity)
        if claim is None:
            return False
        try:
            skill = self._registry.resolve(claim.skill_id, claim.contract_version)
            handler = self._handlers[claim.skill_id, claim.contract_version]
        except KeyError:
            await self._record(
                claim, StepCompletion(Outcome.FAILED, "skill_unavailable")
            )
            return True
        try:
            inputs = _resolve_inputs(claim, skill, self._registry)
            validate_safe_values(
                inputs.model_dump(mode="json", by_alias=True), self._protected
            )
        except (IndexError, KeyError, ValueError):
            await self._record(claim, StepCompletion(Outcome.FAILED, "invalid_inputs"))
            return True
        if handler.preflight is not None and not handler.preflight(inputs):
            await self._record(claim, StepCompletion(Outcome.FAILED, "invalid_inputs"))
            return True
        if stop.is_set():
            return True

        permit_started = monotonic()
        budget = await self._store.permit(claim, skill, handler.authorize)
        if budget is None:
            return True
        dispatched = skill.effect is Effect.EXTERNAL_EFFECT
        remaining = budget - (monotonic() - permit_started)
        if (
            remaining <= 0
            or stop.is_set()
            or (skill.turn and remaining < skill.turn.minimum_seconds)
        ):
            if skill.turn:
                await self._record(
                    claim,
                    StepCompletion(
                        Outcome.CHECKPOINTED, "insufficient_time", retry_after_seconds=1
                    ),
                    skill=skill,
                )
            if dispatched:
                await self._record(
                    claim,
                    StepCompletion(Outcome.TRANSIENT_NOT_APPLIED),
                    dispatched=True,
                    skill=skill,
                    handler=handler,
                )
            return True
        try:
            async with asyncio.timeout(remaining):
                result = await handler.invoke(inputs, claim.context)
        except TimeoutError:
            # Failed item turns retain their lease until recovery can check child
            # intents and charge the retry budget under the original claim fence.
            if skill.turn:
                return True
            completion = (
                StepCompletion(Outcome.UNCERTAIN, "effect_unverified")
                if dispatched
                else StepCompletion(Outcome.TRANSIENT_NOT_APPLIED)
            )
        except Exception:
            if skill.turn:
                return True
            completion = (
                StepCompletion(Outcome.UNCERTAIN, "effect_unverified")
                if dispatched
                else StepCompletion(Outcome.FAILED, "skill_failed")
            )
        else:
            if isinstance(result, SkillResult):
                completion = self._completion(skill, result)
            else:
                completion = (
                    StepCompletion(Outcome.UNCERTAIN, "effect_unverified")
                    if dispatched
                    else StepCompletion(Outcome.FAILED, "invalid_output")
                )
        if completion.outcome is Outcome.UNCERTAIN and dispatched:
            recovery_started = monotonic()
            recovery = await self._store.begin_reconciliation(claim)
            if recovery is not None:
                await self._reconcile(recovery, recovery_started, stop)
            else:
                self._audit(claim, "workflow_reconciliation", "unverified")
        else:
            await self._record(
                claim, completion, dispatched, skill=skill, handler=handler
            )
        return True

    async def _reconcile(
        self,
        claim: RecoveryClaim,
        started: float,
        stop: asyncio.Event,
    ) -> None:
        if stop.is_set():
            return
        self._audit(claim, "workflow_reconciliation", "reconciling")
        skill = None
        handler = None
        result = StepCompletion(Outcome.UNCERTAIN, "effect_unverified")
        key = (claim.skill_id, claim.contract_version)
        try:
            skill = self._registry.resolve(*key)
            handler = self._handlers.get(key)
        except KeyError:
            pass
        remaining = claim.verification_seconds - (monotonic() - started)
        if (
            skill is not None
            and skill.effect is Effect.EXTERNAL_EFFECT
            and handler is not None
            and handler.verify_effect is not None
            and remaining > 0
        ):
            try:
                async with asyncio.timeout(remaining):
                    evidence = await handler.verify_effect(claim.effect_check())
            except Exception:
                pass
            else:
                if isinstance(evidence, EffectEvidence):
                    if evidence.kind is EvidenceKind.APPLIED:
                        result = self._completion(
                            skill,
                            SkillResult(
                                Outcome.SUCCEEDED,
                                evidence.output,
                                evidence.provider_reference,
                            ),
                        )
                    elif evidence.kind is EvidenceKind.PROVED_NOT_APPLIED:
                        result = StepCompletion(
                            Outcome.TRANSIENT_NOT_APPLIED,
                            retry_after_seconds=evidence.retry_after_seconds,
                        )
        saved = await self._store.finish_reconciliation(
            claim,
            result,
            skill=skill,
            domain_policy=handler.authorize if handler else None,
        )
        self._audit(
            claim,
            "workflow_reconciliation",
            result.outcome.value if saved else "unverified",
        )

    def _completion(self, skill: Skill, result: SkillResult) -> StepCompletion:
        if skill.turn and result.outcome is Outcome.CHECKPOINTED:
            delay = result.retry_after_seconds
            if (
                type(delay) is int
                and 0 <= delay < skill.retry.max_elapsed_seconds
                and result.output is None
            ):
                return StepCompletion(Outcome.CHECKPOINTED, retry_after_seconds=delay)
            return StepCompletion(Outcome.FAILED, "invalid_output")
        if skill.turn and result.outcome is Outcome.UNCERTAIN:
            return StepCompletion(Outcome.UNCERTAIN, "effect_unverified")
        if result.outcome is Outcome.SUCCEEDED:
            reference = result.provider_reference
            if (
                skill.effect is not Effect.EXTERNAL_EFFECT
                or not isinstance(reference, str)
                or not re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", reference)
                or any(secret and secret in reference for secret in self._protected)
            ):
                reference = None
            try:
                output = skill.validate_output(result.output)
                validate_safe_values(output, self._protected)
            except (KeyError, ValueError, RecursionError):
                return StepCompletion(
                    Outcome.FAILED, "invalid_output", provider_reference=reference
                )
            return StepCompletion(
                Outcome.SUCCEEDED, output=output, provider_reference=reference
            )
        if result.outcome is Outcome.BLOCKED:
            return StepCompletion(Outcome.BLOCKED, "authorization_denied")
        if (
            result.outcome is Outcome.UNCERTAIN
            and skill.effect is Effect.EXTERNAL_EFFECT
        ):
            return StepCompletion(Outcome.UNCERTAIN, "effect_unverified")
        if result.outcome is Outcome.TRANSIENT_NOT_APPLIED:
            return StepCompletion(
                Outcome.TRANSIENT_NOT_APPLIED,
                retry_after_seconds=result.retry_after_seconds,
            )
        return StepCompletion(Outcome.FAILED, "skill_failed")

    async def _record(
        self,
        claim: ClaimedStep,
        result: StepCompletion,
        dispatched: bool = False,
        *,
        skill: Skill | None = None,
        handler: StepHandler | None = None,
    ) -> None:
        saved = await self._store.finish(
            claim,
            result,
            dispatched=dispatched,
            skill=skill,
            domain_policy=handler.authorize if handler else None,
        )
        self._audit(
            claim, "workflow_step", result.outcome.value if saved else "unverified"
        )

    @staticmethod
    def _audit(claim: ClaimedStep | RecoveryClaim, operation: str, result: str) -> None:
        LOG.info(
            "actor=%s run=%s position=%d operation=%s result=%s",
            claim.context.scope.actor,
            claim.context.run_id,
            claim.position,
            operation,
            result,
        )
