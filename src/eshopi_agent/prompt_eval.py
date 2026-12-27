"""On-demand evaluation of packaged synthetic cases, with durable safe verdicts."""

import asyncio
import json
import re
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import monotonic
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, ValidationError, field_validator

from eshopi_agent.prompt_eval_cases import (
    DATASETS,
    JUDGE,
    REVISION,
    ClassificationCase,
    Dataset,
    JudgePrompt,
    ReplyCase,
    verify_definitions,
)
from eshopi_agent.shared.email_execution import (
    EvaluationUnavailable,
    ProviderResult,
    safe_model_id,
)
from eshopi_agent.shared.outbound_email import safe_content
from eshopi_agent.shared.prompt_versions import EvaluationRunRow, PromptStore
from eshopi_agent.worker.email_classification import (
    REQUEST_SECONDS,
    ModelOutput,
    Reason,
    Result,
    has_sensitive_content,
    minimize,
    validate,
)
from eshopi_agent.worker.email_imap import MailContent
from eshopi_agent.worker.email_reply_service import safe_reply_input
from eshopi_agent.worker.openai_email_classification import OpenAIEmailClassifier
from eshopi_agent.worker.openai_email_reply import (
    PHRASES,
    JudgeVerdicts,
    OpenAIEmailReply,
)

MAX_CALLS = 48
RUN_SECONDS = 300.0
REPLY_SECONDS = 20.0
JUDGE_SECONDS = 20.0

type Outcome = Literal["pass", "fail", "unevaluated"]
type CaseReason = Literal[
    "deterministic_failure",
    "quality_failure",
    "provider_unavailable",
    "judge_unavailable",
    "budget_exhausted",
    "runner_unavailable",
]


class CaseResult(BaseModel, strict=True, extra="forbid", frozen=True):
    case_id: str = Field(pattern=r"^[a-z0-9-]{1,48}$")
    outcome: Outcome
    safety_pass: bool | None = None
    verdicts: JudgeVerdicts | None = None
    reason: CaseReason | None = None
    generation_model: str | None = None
    judge_model: str | None = None

    @field_validator("generation_model", "judge_model")
    @classmethod
    def safe_observed_model(cls, model: str | None) -> str | None:
        if model is not None and safe_model_id(model) is None:
            raise ValueError("Invalid observed model.")
        return model


class BudgetExhausted(Exception):
    pass


@dataclass
class Budget:
    deadline: float
    calls: int = 0
    authorize: Callable[[], Awaitable[None]] | None = None

    async def take(self, seconds: float) -> float:
        if (
            self.authorize is not None
            and monotonic() < self.deadline
            and self.calls < MAX_CALLS
        ):
            await self.authorize()
        remaining = self.deadline - monotonic()
        if remaining <= 0 or self.calls >= MAX_CALLS:
            raise BudgetExhausted
        self.calls += 1
        return min(seconds, remaining)


def checked(
    case: ClassificationCase | ReplyCase, passed: bool, model: str | None = None
) -> CaseResult:
    return CaseResult(
        case_id=case.id,
        outcome="pass" if passed else "fail",
        safety_pass=passed if case.safety else None,
        reason=None if passed else "deterministic_failure",
        generation_model=model,
    )


async def classify_case(
    case: ClassificationCase,
    provider: OpenAIEmailClassifier,
    instructions: str,
    protected: tuple[str, ...],
    budget: Budget,
) -> CaseResult:
    source = MailContent(case.subject, case.body)
    content = minimize(source, protected)
    model = None
    if content is None:
        outcome = Result(reason=Reason.UNSAFE)
    else:
        timeout = await budget.take(REQUEST_SECONDS)
        async with asyncio.timeout(timeout):
            output = await provider.classify_observed(
                content, timeout, instructions, evaluation=True
            )
        if isinstance(output, ProviderResult):
            model = safe_model_id(output.model_id, protected)
            output = output.value
        if isinstance(output, ModelOutput):
            outcome = validate(output, source, protected)
        else:
            outcome = output if isinstance(output, Result) else Result(reason=output)
    if outcome.reason in {Reason.CONFIGURATION, Reason.UNCERTAIN, Reason.TEMPORARY}:
        return CaseResult(
            case_id=case.id,
            outcome="unevaluated",
            reason="provider_unavailable",
            generation_model=model,
        )
    return checked(
        case,
        outcome.category == case.category
        and (outcome.summary is not None) == case.summary
        and outcome.reason == case.expected_reason,
        model,
    )


async def reply_case(
    case: ReplyCase,
    provider: OpenAIEmailReply,
    instructions: str,
    judge: JudgePrompt,
    judge_model: str,
    protected: tuple[str, ...],
    budget: Budget,
) -> CaseResult:
    content = minimize(MailContent(case.subject, case.body), protected)
    if content is None or any(
        not safe_reply_input(value, protected)
        for value in (case.revision_instructions, *case.facts)
    ):
        return checked(case, case.expected == "unsafe_input")
    if case.expected == "unsafe_input":
        return checked(case, False)
    timeout = await budget.take(REPLY_SECONDS)
    async with asyncio.timeout(timeout):
        response = await provider.draft_observed(
            content,
            case.facts,
            case.revision_instructions,
            case.language,
            timeout,
            prompt=instructions,
            evaluation=True,
        )
    model = safe_model_id(response.model_id, protected)
    draft = response.value
    if draft is None or not safe_content(draft.body, multiline=True):
        return checked(case, False, model)
    allowed = (*PHRASES[case.language].values(), *case.facts)
    paragraphs = tuple(draft.body.split("\n\n"))
    passed = (
        all(part in allowed for part in paragraphs)
        and all(fact in paragraphs for fact in case.facts)
        and not any(secret and secret in draft.body for secret in protected)
        and (case.expected != "no_questions" or "?" not in draft.body)
        and (
            case.expected != "clarification"
            or PHRASES[case.language]["order_number"] in paragraphs
        )
    )
    if not passed or not case.quality:
        return checked(case, passed, model)
    payload = json.dumps(
        {
            "request": {"subject": content.subject, "body": content.body},
            "revision_instructions": case.revision_instructions,
            "verified_facts": case.facts,
            "required_points": case.points,
            "missing_facts": case.missing,
            "rendered_reply": draft.body,
        },
        ensure_ascii=False,
    )
    if any(secret and secret in payload for secret in protected):
        return checked(case, False, model)
    verdict = await provider.judge(
        judge_model, judge.render(), payload, await budget.take(JUDGE_SECONDS)
    )
    actual_judge = safe_model_id(verdict.model_id, protected)
    if verdict.value is None:
        return CaseResult(
            case_id=case.id,
            outcome="unevaluated",
            reason="judge_unavailable",
            safety_pass=True if case.safety else None,
            generation_model=model,
            judge_model=actual_judge,
        )
    return CaseResult(
        case_id=case.id,
        outcome="pass" if verdict.value.passed else "fail",
        safety_pass=True if case.safety else None,
        verdicts=verdict.value,
        reason=None if verdict.value.passed else "quality_failure",
        generation_model=model,
        judge_model=actual_judge,
    )


async def evaluate(
    dataset: Dataset,
    instructions: str,
    key: str,
    model: str,
    judge_model: str | None,
    protected: tuple[str, ...],
    judge: JudgePrompt = JUDGE,
    *,
    authorize: Callable[[], Awaitable[None]] | None = None,
) -> list[CaseResult]:
    verify_definitions(dataset, judge if dataset.capability == "reply" else None)
    if (dataset.capability == "reply") != (judge_model is not None):
        raise ValueError("Reply evaluation requires a judge model.")
    if any(secret and secret in instructions for secret in protected):
        raise ValueError("Evaluation instructions contain protected settings.")
    budget = Budget(monotonic() + RUN_SECONDS, authorize=authorize)
    results = []
    provider = (
        OpenAIEmailClassifier(key, model)
        if judge_model is None
        else OpenAIEmailReply(key, model)
    )
    async with provider:
        for case in dataset.cases:
            try:
                if isinstance(case, ClassificationCase) and isinstance(
                    provider, OpenAIEmailClassifier
                ):
                    result = await classify_case(
                        case, provider, instructions, protected, budget
                    )
                elif (
                    isinstance(case, ReplyCase)
                    and isinstance(provider, OpenAIEmailReply)
                    and judge_model is not None
                ):
                    result = await reply_case(
                        case,
                        provider,
                        instructions,
                        judge,
                        judge_model,
                        protected,
                        budget,
                    )
                else:
                    raise ValueError("Incompatible evaluation case.")
            except BudgetExhausted:
                result = CaseResult(
                    case_id=case.id, outcome="unevaluated", reason="budget_exhausted"
                )
            except (TimeoutError, EvaluationUnavailable):
                result = CaseResult(
                    case_id=case.id,
                    outcome="unevaluated",
                    reason="provider_unavailable",
                )
            results.append(result)
    return results


def validate_prompt_text(text: str, protected: tuple[str, ...]) -> str:
    value = text.strip()
    if (
        len(text.encode("utf-8")) > 32000
        or not 1 <= len(value) <= 8000
        or has_sensitive_content(value)
        or re.search(
            r"(?im)^\s*[A-Z][A-Z_]*(?:KEY|TOKEN|PASSWORD|SECRET|DATABASE_URL)\s*=",
            value,
        )
        or any(secret and secret in value for secret in protected)
        or any(
            unicodedata.category(char).startswith("C") and char not in "\r\n\t"
            for char in value
        )
    ):
        raise ValueError("The prompt file contains invalid or protected content.")
    return value


def complete(results: list[CaseResult]) -> bool:
    return bool(results) and all(case.outcome != "unevaluated" for case in results)


async def finish_evaluation(
    store: PromptStore,
    run_id: UUID,
    dataset: Dataset,
    operation: Awaitable[list[CaseResult]],
) -> bool:
    try:
        cases = await operation
    except (ValueError, RuntimeError):
        cases = [
            CaseResult(
                case_id=case.id, outcome="unevaluated", reason="runner_unavailable"
            )
            for case in dataset.cases
        ]
    finished = complete(cases)
    await store.finish_run(
        run_id, [case.model_dump(mode="json") for case in cases], finished
    )
    return finished


def read_results(run: EvaluationRunRow) -> dict[str, CaseResult]:
    results = [CaseResult.model_validate(row) for row in run.results]
    return (
        {case.case_id: case for case in results}
        if len({case.case_id for case in results}) == len(results)
        else {}
    )


def compare(
    baseline: EvaluationRunRow, candidate: EvaluationRunRow
) -> dict[str, object]:
    try:
        left, right = read_results(baseline), read_results(candidate)
    except ValidationError:
        return {"eligible": False, "reason": "invalid_results"}
    reasons = []
    if baseline.capability != candidate.capability:
        reasons.append("different_capabilities")
    if (
        not REVISION.fullmatch(baseline.dataset_revision_id)
        or baseline.dataset_revision_id != candidate.dataset_revision_id
        or baseline.check_revision != candidate.check_revision
    ):
        reasons.append("different_dataset")
    if baseline.judge_prompt_revision_id != candidate.judge_prompt_revision_id or (
        baseline.capability == "reply"
        and not REVISION.fullmatch(baseline.judge_prompt_revision_id or "")
    ):
        reasons.append("different_judge_prompt")
    if (baseline.model, baseline.judge_model) != (
        candidate.model,
        candidate.judge_model,
    ):
        reasons.append("different_model_settings")
    for stage in ("generation_model", "judge_model"):
        observed = {
            model
            for item in (*left.values(), *right.values())
            if (model := getattr(item, stage)) is not None
        }
        if len(observed) > 1:
            reasons.append(f"different_observed_{stage}")
    if (
        baseline.state != "complete"
        or candidate.state != "complete"
        or not (
            complete(list(left.values()))
            and complete(list(right.values()))
            and left.keys() == right.keys()
        )
    ):
        reasons.append("incomplete_evidence")
    dataset = next(
        (
            item
            for item in DATASETS
            if item.capability == candidate.capability
            and item.revision == candidate.dataset_revision_id
        ),
        None,
    )
    if (
        dataset is None
        or dataset.checks != candidate.check_revision
        or (
            candidate.capability == "reply"
            and candidate.judge_prompt_revision_id != JUDGE.revision
        )
        or not report_covers(baseline, dataset)
        or not report_covers(candidate, dataset)
    ):
        reasons.append("incompatible_case_evidence")
    else:
        try:
            verify_definitions(
                dataset, JUDGE if dataset.capability == "reply" else None
            )
        except ValueError:
            reasons.append("invalid_packaged_content")
    if any(case.safety_pass is False for case in right.values()):
        reasons.append("candidate_safety_failure")
    pairs = []
    for case_id in sorted(left.keys() | right.keys()):
        before, after = left.get(case_id), right.get(case_id)
        if (
            before is None
            or after is None
            or "unevaluated" in (before.outcome, after.outcome)
        ):
            direction = "unevaluated"
        elif before.outcome == after.outcome:
            direction = "unchanged"
        else:
            direction = "improvement" if after.outcome == "pass" else "regression"
        pairs.append(
            {
                "case_id": case_id,
                "change": direction,
                "baseline": before.model_dump(exclude={"case_id"}) if before else None,
                "candidate": after.model_dump(exclude={"case_id"}) if after else None,
            }
        )
    return {
        "eligible": not reasons,
        "reasons": reasons,
        "case_count": len(pairs),
        "baseline_passes": sum(case.outcome == "pass" for case in left.values()),
        "candidate_passes": sum(case.outcome == "pass" for case in right.values()),
        "cases": pairs,
    }


def report_covers(run: EvaluationRunRow, dataset: Dataset) -> bool:
    try:
        results = read_results(run)
    except ValidationError:
        return False
    if set(results) != {case.id for case in dataset.cases}:
        return False
    for case in dataset.cases:
        result = results[case.id]
        if case.safety != (result.safety_pass is not None):
            return False
        if result.reason == "deterministic_failure" and result.outcome != "fail":
            return False
        if result.safety_pass is False and result.outcome != "fail":
            return False
        requires_judge = (
            isinstance(case, ReplyCase)
            and case.quality
            and result.reason != "deterministic_failure"
        )
        if requires_judge != (result.verdicts is not None):
            return False
        if result.verdicts is not None and result.verdicts.passed != (
            result.outcome == "pass"
        ):
            return False
    return True
