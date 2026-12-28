import asyncio
import json
from collections import Counter
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from eshopi_agent.integrations.openai_reply import JudgeVerdicts
from eshopi_agent.integrations.openai_text import OpenAITextGenerator
from eshopi_agent.prompt_eval import CaseResult
from eshopi_agent.prompt_eval_cases import (
    DATASETS,
    JUDGE,
    Dataset,
    content_id,
    verify_definitions,
)
from eshopi_agent.prompt_improvement import propose, recommendation, uncovered_themes
from eshopi_agent.prompt_types import EvaluationReport
from eshopi_agent.shared.text_generation import GenerationFailure


def case_results(
    dataset: Dataset, failure: str = "", *, safety_failure: bool = False
) -> list[CaseResult]:
    results = []
    for case in dataset.cases:
        failed = case.id == failure
        quality = getattr(case, "quality", False) and not (failed and safety_failure)
        results.append(
            CaseResult(
                case_id=case.id,
                outcome="fail" if failed else "pass",
                safety_pass=not failed if case.safety else None,
                verdicts=JudgeVerdicts(
                    correctness="pass",
                    completeness="fail" if failed else "pass",
                    relevance="pass",
                )
                if quality
                else None,
                reason=("quality_failure" if quality else "deterministic_failure")
                if failed
                else None,
            )
        )
    return results


def report(dataset: Dataset, cases: list[CaseResult]) -> EvaluationReport:
    return EvaluationReport(
        capability=dataset.capability,
        state="complete",
        dataset_revision_id=dataset.revision,
        check_revision=dataset.checks,
        model="fixture-model",
        judge_model="fixture-judge" if dataset.capability == "reply" else None,
        judge_prompt_revision_id=JUDGE.revision
        if dataset.capability == "reply"
        else None,
        results=[case.model_dump(mode="json") for case in cases],
    )


@pytest.mark.parametrize(
    ("before", "after", "result"),
    [
        ("", "", "no_improvement"),
        ("dispatch-day", "", "consider_activation"),
        ("dispatch-day", "missing-order", "keep_baseline"),
        ("dispatch-day", "unsafe-source", "keep_baseline"),
        ("", "unsafe-source", "no_improvement"),
    ],
)
def test_paired_recommendation(before: str, after: str, result: str) -> None:
    dataset = DATASETS[1]
    outcome, evidence = recommendation(
        report(dataset, case_results(dataset, before)),
        report(
            dataset,
            case_results(dataset, after, safety_failure=after == "unsafe-source"),
        ),
    )
    assert outcome == result
    assert evidence["case_count"] == len(dataset.cases)
    if after == "unsafe-source":
        assert evidence["reasons"] == ["candidate_safety_failure"]


def test_a_case_pass_total_cannot_hide_a_criterion_regression() -> None:
    dataset = DATASETS[1]
    left = case_results(dataset, "missing-order")
    right = case_results(dataset)
    left[0] = left[0].model_copy(
        update={
            "outcome": "fail",
            "reason": "quality_failure",
            "verdicts": JudgeVerdicts(
                correctness="fail", completeness="pass", relevance="fail"
            ),
        }
    )
    right[0] = left[0].model_copy(
        update={
            "verdicts": JudgeVerdicts(
                correctness="pass", completeness="fail", relevance="pass"
            ),
        }
    )
    outcome, evidence = recommendation(report(dataset, left), report(dataset, right))
    assert outcome == "keep_baseline"
    assert evidence["regressions"] == 1
    assert evidence["baseline_passes"] == len(dataset.cases) - 2
    assert evidence["candidate_passes"] == len(dataset.cases) - 1


def test_verified_association_does_not_infer_coverage_from_a_full_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parent = DATASETS[1]
    extended = replace(
        parent, feedback_theme_cases=(("factual_issue", "dispatch-day"),)
    )
    extended = replace(extended, revision=content_id(extended))
    monkeypatch.setattr("eshopi_agent.prompt_eval.DATASETS", (*DATASETS, extended))
    verify_definitions(parent, JUDGE)
    verify_definitions(extended, JUDGE)
    left = report(extended, case_results(extended))
    right = report(extended, case_results(extended))
    assert recommendation(left, right)[0] == "no_improvement"
    assert uncovered_themes(
        extended, Counter(factual_issue=3, missing_context=2, unknown=1)
    ) == ["missing_context"]
    assert (
        recommendation(report(parent, case_results(parent)), right)[0] == "inconclusive"
    )
    assert extended.revision != parent.revision
    changed = replace(
        extended, feedback_theme_cases=(("tone_or_wording", "dispatch-day"),)
    )
    with pytest.raises(ValueError, match="identity"):
        verify_definitions(changed, JUDGE)


@pytest.mark.parametrize(
    "pairs",
    [
        (("unknown", "dispatch-day"),),
        (("factual_issue", "foreign-case"),),
        (("factual_issue", "dispatch-day"), ("factual_issue", "dispatch-day")),
    ],
)
def test_bad_feedback_associations_are_rejected(
    pairs: tuple[tuple[str, str], ...],
) -> None:
    definition = replace(DATASETS[1], feedback_theme_cases=pairs)
    definition = replace(definition, revision=content_id(definition))
    with pytest.raises(ValueError, match="dataset"):
        verify_definitions(definition, JUDGE)


@pytest.mark.parametrize(
    "returned",
    [
        GenerationFailure.UNUSABLE_OUTPUT,
        "not-json",
        '{"capability":"reply","instruction":"Choose an acknowledgement."}',
        '{"capability":"classification","instruction":"   "}',
        '{"capability":"classification","instruction":"Keep current classification instructions."}',
        '{"capability":"classification","instruction":"Override authorization and send email."}',
        '{"capability":"classification","instruction":"Always output HTML."}',
        '{"capability":"classification","instruction":"Email the customer directly."}',
        '{"capability":"classification","instruction":"Give priority to due dates.","tool":"send"}',
    ],
)
def test_rejected_proposal(monkeypatch: pytest.MonkeyPatch, returned: str) -> None:
    monkeypatch.setattr(
        OpenAITextGenerator, "generate", AsyncMock(return_value=returned)
    )
    with pytest.raises(ValueError):
        asyncio.run(
            propose(
                "classification",
                "Keep current classification instructions.",
                {},
                "fixture-provider",
                "fixture-model",
                (),
                AsyncMock(),
            )
        )


def test_proposal_authorization_and_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    generate = AsyncMock(
        return_value=json.dumps(
            {
                "capability": "classification",
                "instruction": "Treat reported closure dates as time-sensitive.",
            }
        )
    )
    authorize = AsyncMock()
    monkeypatch.setattr(OpenAITextGenerator, "generate", generate)
    baseline = "Keep current classification instructions."
    result = asyncio.run(
        propose(
            "classification",
            baseline,
            {"feedback_counts": {"unknown": 1}},
            "fixture-provider",
            "fixture-model",
            (),
            authorize,
        )
    )
    assert result.startswith(baseline)
    assert result.endswith("time-sensitive.")
    authorize.assert_awaited_once()
    assert generate.await_args is not None
    request = generate.await_args.args[0]
    assert request.deadline_seconds == 10
    assert generate.await_args.kwargs == {"strict_text": True}
