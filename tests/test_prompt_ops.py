import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from eshopi_agent import prompt_ops
from eshopi_agent.persistence.prompts.versions import PromptStore
from eshopi_agent.prompt_eval import CaseResult, compare
from eshopi_agent.prompt_eval_cases import DATASETS, JUDGE
from eshopi_agent.prompt_ops import main, reviewed_prompt
from eshopi_agent.prompt_types import EvaluationReport
from tests.fixtures.credential_store import restricted_roles, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.test_scheduled_repository import run


def test_operator_arguments_and_secret_diagnostics(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as error:
        main(["evaluate", "--capability", "synthetic-unknown"])
    assert error.value.code == 2
    assert "synthetic-unknown" not in capsys.readouterr().err
    path = tmp_path / "candidate.txt"
    path.write_text("OPENAI_API_KEY=forbidden-synthetic-value", encoding="utf-8")
    with pytest.raises(ValueError, match="protected content") as invalid:
        reviewed_prompt(path, ())
    assert "forbidden-synthetic-value" not in str(invalid.value)
    path.write_text(
        "Classify messages according to the reviewed policy.", encoding="utf-8"
    )
    assert reviewed_prompt(path, ()).startswith("Classify")


def test_comparison_rejects_missing_judge_verdict_or_different_identity() -> None:
    dataset = DATASETS[1]
    results = [
        CaseResult(
            case_id=case.id, outcome="pass", safety_pass=True if case.safety else None
        )
        for case in dataset.cases
    ]

    def report(judge_id: str | None) -> EvaluationReport:
        return EvaluationReport(
            capability="reply",
            dataset_revision_id=dataset.revision,
            check_revision=dataset.checks,
            judge_prompt_revision_id=judge_id,
            model="gen",
            judge_model="judge",
            state="complete",
            results=[case.model_dump(mode="json") for case in results],
        )

    assert compare(report(JUDGE.revision), report(JUDGE.revision))["eligible"] is False
    assert (
        compare(report(JUDGE.revision), report("sha256:" + "0" * 64))["eligible"]
        is False
    )
    assert compare(report(JUDGE.revision), report(None))["eligible"] is False


@pytest.mark.postgres
def test_non_owner_cannot_open_operator_context() -> None:
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):

        async def scenario() -> None:
            async with scoped_store(PromptStore(url), url, roles["worker"]) as store:
                with pytest.raises(ValueError, match="database owner"):
                    await store.authorize()

        run(scenario())


@pytest.mark.postgres
def test_operator_runs_and_compares_synthetic_cases(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dataset = DATASETS[0]
    with isolated_database() as (url, _, _):
        monkeypatch.setenv(
            "ESHOPI_DATABASE_URL", url.render_as_string(hide_password=False)
        )
        monkeypatch.setenv("OPENAI_API_KEY", "synthetic-provider-only")
        monkeypatch.setenv("OPENAI_MODEL", "synthetic-model")
        monkeypatch.setattr(
            prompt_ops, "PromptStore", lambda _: scoped_store(PromptStore(url), url)
        )
        reports = [
            [
                CaseResult(
                    case_id=case.id,
                    outcome="fail" if case.id == failed else "pass",
                    reason="deterministic_failure" if case.id == failed else None,
                    safety_pass=True if case.safety else None,
                )
                for case in dataset.cases
            ]
            for failed in ("closure", "meeting")
        ]
        evaluate = AsyncMock(side_effect=reports)
        monkeypatch.setattr(prompt_ops, "evaluate", evaluate)
        capability = ["--capability", "classification"]
        candidate = tmp_path / "candidate.txt"
        candidate.write_text("Use the reviewed classification rules.", encoding="utf-8")
        assert (
            main(
                [
                    "register",
                    *capability,
                    "--version",
                    "candidate",
                    "--instructions-file",
                    str(candidate),
                ]
            )
            == 0
        )
        capsys.readouterr()

        run_ids = []
        for version in ("baseline-v1", "candidate"):
            assert (
                main(
                    [
                        "evaluate",
                        *capability,
                        "--version",
                        version,
                        "--dataset",
                        dataset.revision,
                    ]
                )
                == 0
            )
            result = json.loads(capsys.readouterr().out)
            assert result["state"] == "complete"
            run_ids.append(result["run_id"])
        assert evaluate.await_count == 2
        ids = ["--baseline-run", run_ids[0], "--candidate-run", run_ids[1]]
        assert main(["compare", *ids]) == 0
        comparison = json.loads(capsys.readouterr().out)
        assert comparison["eligible"] and comparison["case_count"] == len(dataset.cases)
        assert {case["change"] for case in comparison["cases"]} == {
            "improvement",
            "regression",
            "unchanged",
        }
        assert main(["list", *capability]) == 0
        assert json.loads(capsys.readouterr().out)["active_version"] == "baseline-v1"
