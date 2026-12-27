import asyncio
from dataclasses import replace
from datetime import datetime
from uuid import UUID

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from eshopi_agent.persistence.prompts.models import (
    PromptActivationRow,
    PromptVersionRow,
)
from eshopi_agent.persistence.prompts.versions import PromptStore
from eshopi_agent.prompt_eval import CaseResult
from eshopi_agent.prompt_eval_cases import DATASETS
from eshopi_agent.prompt_ops import verify_activation
from tests.fixtures.credential_store import scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.test_scheduled_repository import run


async def completed_run(store: PromptStore, version: str) -> UUID:
    dataset = DATASETS[0]
    run_id, _ = await store.begin_run(
        "classification",
        version,
        dataset.revision,
        dataset.checks,
        None,
        "synthetic-model",
        None,
    )
    await store.finish_run(
        run_id,
        [
            CaseResult(
                case_id=case.id,
                outcome="pass",
                safety_pass=True if case.safety else None,
            ).model_dump(mode="json")
            for case in dataset.cases
        ],
        True,
    )
    return run_id


@pytest.mark.postgres
def test_activation_serializes_and_records_database_transition_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with isolated_database() as (url, _, _):

        async def scenario() -> None:
            async with scoped_store(PromptStore(url), url) as store:
                await store.register(
                    "classification", "candidate", "Synthetic candidate instructions."
                )
                active = await store.inventory("classification")
                reply_before = await store.inventory("reply")
                expected = active["activation_id"]
                assert isinstance(expected, int)
                baseline = await completed_run(store, "baseline-v1")
                candidate = await completed_run(store, "candidate")
                assert (await store.inventory("classification"))[
                    "activation_id"
                ] == expected

                async with store._session.begin() as locker:
                    await locker.execute(
                        select(PromptVersionRow.id)
                        .where(
                            PromptVersionRow.capability == "classification",
                            PromptVersionRow.version == "baseline-v1",
                        )
                        .with_for_update()
                    )
                    attempted = [
                        asyncio.create_task(
                            store.transition(
                                "classification",
                                expected,
                                evidence=(baseline, candidate),
                                verify=verify_activation,
                            )
                        )
                        for _ in range(2)
                    ]
                    async with store._session() as observer:
                        for _ in range(40):
                            blocked = await observer.scalar(
                                text("""
                                SELECT count(*) FROM pg_stat_activity
                                WHERE datname = current_database() AND wait_event_type = 'Lock'
                                  AND query LIKE '%FOR UPDATE%'
                            """)
                            )
                            if blocked == 2:
                                break
                            await observer.rollback()
                            await asyncio.sleep(0.025)
                        else:
                            pytest.fail(
                                "Activation requests did not wait for the seed lock."
                            )
                    release_after = await locker.scalar(
                        text("SELECT clock_timestamp()")
                    )
                outcomes = await asyncio.gather(*attempted, return_exceptions=True)
                successes = [entry for entry in outcomes if isinstance(entry, dict)]
                assert len(successes) == 1
                assert any(
                    isinstance(entry, ValueError)
                    and "active prompt changed" in str(entry)
                    for entry in outcomes
                )
                id_ = successes[0]["activation_id"]
                assert isinstance(id_, int)
                recorded = successes[0]["transition_recorded_at"]
                assert isinstance(recorded, str)
                assert datetime.fromisoformat(recorded) >= release_after
                assert await store.inventory("reply") == reply_before

                async with store._session() as session:
                    row = await session.get(PromptActivationRow, id_)
                    assert row is not None
                    assert (row.baseline_run_id, row.candidate_run_id) == (
                        baseline,
                        candidate,
                    )
                    assert row.actor == await session.scalar(
                        text("SELECT current_user")
                    )
                restored = await store.transition(
                    "classification", id_, restore_version="baseline-v1"
                )
                next_id = restored["activation_id"]
                assert isinstance(next_id, int) and next_id > id_
                with pytest.raises(ValueError, match="active prompt changed"):
                    await store.transition(
                        "classification", expected, restore_version="candidate"
                    )

                with monkeypatch.context() as override:
                    dataset = DATASETS[0]
                    changed = replace(
                        dataset.cases[0], body="Changed synthetic fixture."
                    )
                    tampered = replace(dataset, cases=(changed, *dataset.cases[1:]))
                    override.setattr(
                        "eshopi_agent.prompt_eval.DATASETS", (tampered, DATASETS[1])
                    )
                    with pytest.raises(ValueError, match="ineligible"):
                        await store.transition(
                            "classification",
                            next_id,
                            evidence=(baseline, candidate),
                            verify=verify_activation,
                        )

                def reject_commit(session: Session) -> None:
                    if any(
                        isinstance(row, PromptActivationRow)
                        for row in session.identity_map.values()
                    ):
                        raise RuntimeError("synthetic audit transaction rollback")

                event.listen(Session, "before_commit", reject_commit)
                try:
                    with pytest.raises(
                        RuntimeError, match="audit transaction rollback"
                    ):
                        await store.transition(
                            "classification",
                            next_id,
                            evidence=(baseline, candidate),
                            verify=verify_activation,
                        )
                finally:
                    event.remove(Session, "before_commit", reject_commit)
                assert (await store.inventory("classification"))[
                    "activation_id"
                ] == next_id

        run(scenario())
