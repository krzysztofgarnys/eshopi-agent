import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from eshopi_agent import prompt_improvement
from eshopi_agent.persistence.prompts.versions import PromptStore
from eshopi_agent.prompt_eval import Budget
from eshopi_agent.prompt_eval_cases import DATASETS


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (TimeoutError, "timeout"),
        (asyncio.CancelledError, "interrupted"),
        (prompt_improvement.EvidenceChanged, "evidence_changed"),
    ],
)
def test_incomplete_request_has_a_safe_correlated_outcome(
    monkeypatch: pytest.MonkeyPatch,
    error: type[BaseException],
    reason: str,
) -> None:
    store = AsyncMock(spec=PromptStore)

    async def interrupted(*args: object) -> tuple[str, str]:
        output = args[-1]
        assert isinstance(output, dict)
        output.update(
            candidate_version="fixture-candidate", feedback_counts={"factual_issue": 1}
        )
        raise error

    monkeypatch.setattr(prompt_improvement, "run_improvement", interrupted)
    result, status = asyncio.run(
        prompt_improvement.improve(
            store,
            "classification",
            DATASETS[0],
            "fixture-provider",
            "fixture-model",
            None,
            (),
            None,
            True,
        )
    )
    assert status == 1
    assert result["outcome"] == "inconclusive"
    assert result["reason"] == reason
    assert result["candidate_version"] == "fixture-candidate"
    assert "feedback_counts" not in result
    assert store.start_improvement.await_args is not None
    request_id = store.start_improvement.await_args.args[0]
    assert str(request_id) == result["request_id"]
    store.finish_improvement.assert_awaited_once_with(
        request_id, "inconclusive", reason
    )
    store.transition.assert_not_called()


def test_failed_finalization_never_reports_a_favorable_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = AsyncMock(spec=PromptStore)
    store.finish_improvement.side_effect = SQLAlchemyError("Fixture storage failure.")
    monkeypatch.setattr(
        prompt_improvement,
        "run_improvement",
        AsyncMock(return_value=("consider_activation", "")),
    )
    result, status = asyncio.run(
        prompt_improvement.improve(
            store,
            "classification",
            DATASETS[0],
            "fixture-provider",
            "fixture-model",
            None,
            (),
            None,
            True,
        )
    )
    assert status == 1
    assert result["outcome"] == "failed"
    assert "recommendation" not in result
    store.transition.assert_not_called()


def test_inconclusive_comparison_can_report_independently_verified_coverage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = AsyncMock(spec=PromptStore)

    async def stale(*args: object) -> tuple[str, str]:
        output = args[-1]
        assert isinstance(output, dict)
        output["uncovered_feedback_themes"] = ["missing_context"]
        return "inconclusive", "stale_baseline"

    monkeypatch.setattr(prompt_improvement, "run_improvement", stale)
    result, status = asyncio.run(
        prompt_improvement.improve(
            store,
            "reply",
            DATASETS[1],
            "fixture-provider",
            "fixture-model",
            "fixture-judge",
            (),
            None,
            True,
        )
    )
    assert status == 1
    assert result["uncovered_feedback_themes"] == ["missing_context"]
    assert "recommendation" not in result


def test_evaluation_budget_checks_authority_before_each_allocated_provider_call() -> (
    None
):
    from time import monotonic

    authorize = AsyncMock(side_effect=[None, prompt_improvement.EvidenceChanged])

    async def scenario() -> None:
        budget = Budget(monotonic() + 10, authorize=authorize)
        assert 0 < await budget.take(8) <= 8
        with pytest.raises(prompt_improvement.EvidenceChanged):
            await budget.take(8)
        assert budget.calls == 1

    asyncio.run(scenario())
    assert authorize.await_count == 2
