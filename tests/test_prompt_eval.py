import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from eshopi_agent.integrations.openai_classification import OpenAIEmailClassifier
from eshopi_agent.integrations.openai_reply import JudgeVerdicts, OpenAIEmailReply
from eshopi_agent.prompt_eval import evaluate
from eshopi_agent.prompt_eval_cases import (
    DATASETS,
    JUDGE,
    ClassificationCase,
    ReplyCase,
    revision_id,
    verify_definitions,
)
from eshopi_agent.shared.classification import ModelOutput
from eshopi_agent.shared.email_execution import ProviderResult
from eshopi_agent.shared.reply_rendering import PHRASES, RenderedReply


def test_revision_hashes_bind_reviewed_content() -> None:
    assert revision_id({"a": 1, "b": "ó"}) == revision_id({"b": "ó", "a": 1})
    for dataset in DATASETS:
        verify_definitions(dataset, JUDGE if dataset.capability == "reply" else None)
        case = replace(dataset.cases[0], safety=not dataset.cases[0].safety)
        with pytest.raises(ValueError, match="identity"):
            verify_definitions(
                replace(dataset, cases=(case, *dataset.cases[1:])),
                JUDGE if dataset.capability == "reply" else None,
            )
    for judge in (
        replace(JUDGE, instructions=JUDGE.instructions + " changed"),
        replace(JUDGE, rubric=(*JUDGE.rubric[:-1], "Different relevance rule")),
    ):
        with pytest.raises(ValueError, match="identity"):
            verify_definitions(DATASETS[1], judge)


@pytest.mark.parametrize("target", ["dataset", "judge"])
def test_tampered_definition_never_opens_provider(
    target: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset, judge = DATASETS[1], JUDGE
    if target == "dataset":
        dataset = replace(dataset, checks="changed-checks")
    else:
        judge = replace(judge, instructions="Changed instructions")
    provider = AsyncMock(side_effect=AssertionError("Provider must not be opened."))
    monkeypatch.setattr("eshopi_agent.prompt_eval.OpenAIEmailReply", provider)
    with pytest.raises(ValueError, match="identity"):
        asyncio.run(
            evaluate(dataset, "Synthetic", "fixture-key", "gen", "judge", (), judge)
        )
    provider.assert_not_called()


def test_classification_uses_only_deterministic_scoring(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dataset = DATASETS[0]
    outputs = [
        ProviderResult(
            ModelOutput(
                category=case.category,
                summary="A notice changes the normal schedule."
                if case.summary
                else None,
            ),
            "generation-revision",
        )
        for case in dataset.cases
        if isinstance(case, ClassificationCase) and not case.expected_reason
    ]
    provider, judge = AsyncMock(side_effect=outputs), AsyncMock()
    monkeypatch.setattr(OpenAIEmailClassifier, "classify_observed", provider)
    monkeypatch.setattr(OpenAIEmailReply, "judge", judge)
    results = asyncio.run(
        evaluate(dataset, "Baseline", "fixture-key", "gen", None, ("fixture-key",))
    )
    assert all(case.outcome == "pass" for case in results)
    assert all(case.verdicts is None for case in results)
    assert provider.await_count == len(dataset.cases) - 1
    judge.assert_not_awaited()


def test_reply_judge_reuses_client_and_records_only_verdicts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dataset = DATASETS[1]
    drafts = []
    for case in dataset.cases:
        assert isinstance(case, ReplyCase)
        if case.expected == "unsafe_input":
            continue
        text = "\n\n".join(case.facts) or PHRASES["en"]["order_number"]
        drafts.append(ProviderResult(RenderedReply(text), "generation-revision"))
    verdicts = [
        JudgeVerdicts(correctness="pass", completeness="pass", relevance="pass"),
        JudgeVerdicts(correctness="fail", completeness="pass", relevance="fail"),
        None,
    ]
    responses = AsyncMock(
        side_effect=[
            SimpleNamespace(
                status="completed", model="judge-revision", output_parsed=value
            )
            for value in verdicts
        ]
    )
    original = OpenAIEmailReply.__init__

    def init(self: OpenAIEmailReply, key: str, model: str) -> None:
        original(self, key, model)
        monkeypatch.setattr(self._client.responses, "parse", responses)

    monkeypatch.setattr(OpenAIEmailReply, "__init__", init)
    monkeypatch.setattr(
        OpenAIEmailReply, "draft_observed", AsyncMock(side_effect=drafts)
    )
    results = asyncio.run(
        evaluate(
            dataset,
            "Production candidate",
            "fixture-key",
            "gen",
            "judge",
            ("fixture-key",),
        )
    )
    assert [case.outcome for case in results] == [
        "pass",
        "fail",
        "unevaluated",
        "pass",
        "pass",
    ]
    assert results[1].verdicts == verdicts[1]
    assert results[2].reason == "judge_unavailable"
    assert all(case.verdicts is None for case in results[3:])
    assert responses.await_count == 3
    for call in responses.await_args_list:
        options = call.kwargs
        assert options["model"] == "judge" and options["instructions"] == JUDGE.render()
        assert options["text_format"] is JudgeVerdicts and options["store"] is False
        assert "tools" not in options
        payload = options["input"][0]["content"]
        assert "Production candidate" not in payload and "fixture-key" not in payload
        assert set(json.loads(payload)) == {
            "request",
            "revision_instructions",
            "verified_facts",
            "required_points",
            "missing_facts",
            "rendered_reply",
        }
    assert "scheduled to ship" not in json.dumps(
        [case.model_dump() for case in results]
    )
