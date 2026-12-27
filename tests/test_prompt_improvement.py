import json
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import ProgrammingError

from alembic import command
from eshopi_agent import prompt_improvement, prompt_ops
from eshopi_agent.persistence.prompts.models import ImprovementRow
from eshopi_agent.persistence.prompts.versions import PromptStore
from eshopi_agent.prompt_eval_cases import DATASETS
from tests.fixtures.credential_store import restricted_roles, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.test_prompt_improvement_recommendation import case_results
from tests.test_scheduled_repository import run


@pytest.mark.postgres
def test_upgrade_preserves_feature_014_prompt_records() -> None:
    with isolated_database("0012_prompt_versions_evals") as (_, connection, config):
        connection.execute(
            text("""
            INSERT INTO email_prompt_versions (capability, version, instructions, actor)
            VALUES ('reply', 'previous-candidate', 'Fixture instructions.', current_user)
        """)
        )
        connection.commit()
        command.upgrade(config, "head")
        versions = connection.execute(
            text("SELECT version FROM email_prompt_versions WHERE capability = 'reply'")
        ).scalars()
        assert set(versions) == {"baseline-v1", "previous-candidate"}
        assert (
            connection.scalar(text("SELECT count(*) FROM email_prompt_improvements"))
            == 0
        )


@pytest.mark.postgres
def test_improve_cli_and_stale_activation(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    dataset = DATASETS[0]
    with isolated_database() as (url, _, _):
        monkeypatch.setenv(
            "ESHOPI_DATABASE_URL", url.render_as_string(hide_password=False)
        )
        monkeypatch.setenv("OPENAI_API_KEY", "fixture-provider")
        monkeypatch.setenv("OPENAI_MODEL", "fixture-model")
        monkeypatch.setattr(
            prompt_ops, "PromptStore", lambda _: scoped_store(PromptStore(url), url)
        )

        async def seed() -> None:
            async with scoped_store(PromptStore(url), url) as store:
                run_id, _ = await store.begin_run(
                    "classification",
                    "baseline-v1",
                    dataset.revision,
                    dataset.checks,
                    None,
                    "fixture-model",
                    None,
                )
                await store.finish_run(
                    run_id,
                    [
                        case.model_dump(mode="json")
                        for case in case_results(dataset, "closure")
                    ],
                    True,
                )

        invocation = [
            "improve",
            "--capability",
            "classification",
            "--dataset",
            dataset.revision,
        ]
        generate = AsyncMock(return_value="Synthetic scoped candidate.")
        monkeypatch.setattr(prompt_improvement, "propose", generate)
        evaluate = AsyncMock(
            side_effect=[
                case_results(dataset, "closure"),
                case_results(dataset),
                case_results(dataset),
                case_results(dataset),
            ]
        )
        monkeypatch.setattr(prompt_improvement, "evaluate", evaluate)
        assert prompt_ops.main(invocation) == 1
        assert json.loads(capsys.readouterr().out)["reason"] == "provider_denied"
        assert prompt_ops.main([*invocation, "--approve-provider-processing"]) == 0
        assert json.loads(capsys.readouterr().out)["outcome"] == "insufficient_evidence"
        generate.assert_not_called()
        evaluate.assert_not_called()
        run(seed())

        assert prompt_ops.main([*invocation, "--approve-provider-processing"]) == 0
        improved = json.loads(capsys.readouterr().out)
        assert improved["outcome"] == "consider_activation"
        assert improved["comparison"]["baseline_passes"] == len(dataset.cases) - 1
        assert (
            improved["baseline_dataset_revision"]
            == improved["candidate_dataset_revision"]
            == dataset.revision
        )

        assert prompt_ops.main([*invocation, "--approve-provider-processing"]) == 0
        tie = json.loads(capsys.readouterr().out)
        assert tie["outcome"] == "no_improvement"
        assert tie["recommendation"] == "No improvement demonstrated"
        assert tie["baseline_activation"] == improved["baseline_activation"]

        async def transition() -> None:
            async with scoped_store(PromptStore(url), url) as store:
                expected = improved["baseline_activation"]
                ids = (
                    UUID(improved["baseline_run_id"]),
                    UUID(improved["candidate_run_id"]),
                )
                alternative = (ids[0], UUID(tie["candidate_run_id"]))
                with pytest.raises(ValueError, match="ineligible"):
                    await store.transition(
                        "classification",
                        expected,
                        evidence=alternative,
                        verify=prompt_ops.verify_activation,
                    )
                active = await store.transition(
                    "classification",
                    expected,
                    evidence=ids,
                    verify=prompt_ops.verify_activation,
                )
                assert active["changed"]
                assert isinstance(active["activation_id"], int)
                restored = await store.transition(
                    "classification",
                    active["activation_id"],
                    restore_version="baseline-v1",
                )
                assert isinstance(restored["activation_id"], int)
                with pytest.raises(ValueError, match="ineligible"):
                    await store.transition(
                        "classification",
                        restored["activation_id"],
                        evidence=ids,
                        verify=prompt_ops.verify_activation,
                    )

        run(transition())


@pytest.mark.postgres
def test_audit_denial_atomicity_and_interrupted_pair() -> None:
    dataset = DATASETS[0]
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):

        async def scenario() -> None:
            from uuid import uuid4

            request_id = uuid4()
            async with scoped_store(PromptStore(url), url, roles["worker"]) as worker:
                with pytest.raises(ValueError, match="database owner"):
                    await worker.start_improvement(request_id, "classification")
                with pytest.raises(ProgrammingError, match="permission denied"):
                    async with worker._session() as session:
                        await session.execute(select(ImprovementRow))
            async with scoped_store(PromptStore(url), url) as store:
                await store.start_improvement(request_id, "classification")
                await store.capture_baseline(request_id, "classification")
                await store.register(
                    "classification",
                    "interrupted",
                    "Fixture candidate.",
                    improvement_id=request_id,
                )
                with pytest.raises(ValueError, match="cannot link"):
                    await store.begin_run(
                        "classification",
                        "interrupted",
                        dataset.revision,
                        dataset.checks,
                        None,
                        "fixture-model",
                        None,
                        improvement_id=request_id,
                    )
                async with store._session() as session:
                    state = await session.get(ImprovementRow, request_id)
                    assert state is not None
                    assert state.candidate_id is not None
                    assert state.baseline_run_id is None and state.finished_at is None
                with pytest.raises(ValueError, match="pair"):
                    await store.finish_improvement(
                        request_id, "consider_activation", None
                    )
                await store.finish_improvement(
                    request_id, "inconclusive", "interrupted"
                )
                with pytest.raises(ValueError, match="unavailable"):
                    await store.finish_improvement(
                        request_id, "failed", "operation_failed"
                    )

        run(scenario())
