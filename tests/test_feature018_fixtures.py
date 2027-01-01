from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy.engine import URL

from alembic import command
from tests.fixtures.credential_store import restricted_roles
from tests.fixtures.email_monitoring import isolated_database
from tests.fixtures.feature018 import BASE, HEAD, ProviderProbe, populate, session


@pytest.mark.postgres
def test_independent_worker_sessions_and_sentinel_cleanup() -> None:
    barrier = Barrier(2, timeout=10)

    def inspect(url: URL, worker: str, actor: int) -> None:
        with session(url, worker) as conn:
            barrier.wait()
            assert (
                conn.exec_driver_sql("SELECT actor_id FROM workflow_runs").scalar_one()
                == actor
            )
            assert (
                conn.exec_driver_sql(
                    "SELECT count(*) FROM mail_notification_batches WHERE 44=ANY(pending_uids)"
                ).scalar_one()
                == 2
            )
            assert conn.exec_driver_sql(
                "SELECT pg_try_advisory_xact_lock(%s)", (actor,)
            ).scalar_one()

    with isolated_database(BASE) as (first, c, _), restricted_roles(c) as roles:
        actor = populate(c)
        before = c.exec_driver_sql(
            "SELECT to_regclass('public.workflow_runs')"
        ).scalar_one()
        with isolated_database(BASE) as (second, d, config):
            other = populate(d)
            schema = d.exec_driver_sql("SELECT current_schema()").scalar_one()
            d.commit()
            assert other != actor
            with restricted_roles(d) as peers, ThreadPoolExecutor(2) as pool:
                one = pool.submit(inspect, first, roles["worker"], actor)
                two = pool.submit(inspect, second, peers["worker"], other)
                one.result()
                two.result()
            command.upgrade(config, HEAD)
            assert (
                d.exec_driver_sql(
                    "SELECT version_num FROM alembic_version"
                ).scalar_one()
                == HEAD
            )
            d.exec_driver_sql("DELETE FROM workflow_step_runs")
            d.rollback()
            assert (
                d.exec_driver_sql(
                    "SELECT count(*) FROM workflow_step_runs"
                ).scalar_one()
                == 1
            )
            d.commit()
        assert (
            c.exec_driver_sql("SELECT to_regnamespace(%s)", (schema,)).scalar_one()
            is None
        )
        assert (
            c.exec_driver_sql("SELECT to_regclass('public.workflow_runs')").scalar_one()
            == before
        )
        with session(first, roles["worker"]) as w:
            assert (
                w.exec_driver_sql("SELECT actor_id FROM workflow_runs").scalar_one()
                == actor
            )
        with session(first) as owner:
            assert (
                owner.exec_driver_sql(
                    "SELECT version_num FROM alembic_version"
                ).scalar_one()
                == BASE
            )
            assert (
                owner.exec_driver_sql(
                    "INSERT INTO mutation_receipts(delivery_key) VALUES ('baseline') ON CONFLICT DO NOTHING"
                ).rowcount
                == 0
            )
        probe = ProviderProbe()
        first_call = probe.submit()
        probe.advance(1)
        assert probe.calls == 1 and probe.now > first_call


@pytest.mark.postgres
def test_parallel_upgrade_in_independent_alembic_processes() -> None:
    import subprocess
    import sys

    child = """
from alembic import command
from tests.fixtures.email_monitoring import isolated_database
from tests.fixtures.feature018 import BASE,HEAD,populate,session
with isolated_database(BASE) as (url,c,config):
    actor=populate(c)
    command.upgrade(config,HEAD)
    with session(url) as owner:
        assert owner.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()==HEAD
        assert owner.exec_driver_sql("SELECT actor_id FROM workflow_runs").scalar_one()==actor
        print(owner.exec_driver_sql("SELECT current_schema()").scalar_one())
"""
    with ThreadPoolExecutor(2) as pool:
        jobs = [
            pool.submit(
                subprocess.run,
                [sys.executable, "-B", "-c", child],
                capture_output=True,
                text=True,
                timeout=90,
                check=True,
            )
            for _ in range(2)
        ]
        schemas = {job.result().stdout.strip() for job in jobs}
    assert len(schemas) == 2
    with isolated_database(BASE) as (_, c, _):
        for name in schemas:
            assert name.startswith("mail_test_")
            assert (
                c.exec_driver_sql("SELECT to_regnamespace(%s)", (name,)).scalar_one()
                is None
            )


@pytest.mark.postgres
def test_existing_v1_import_and_receipt_replay_across_upgrade() -> None:
    import asyncio
    import json

    from eshopi_agent.persistence.workflows.definitions import (
        PostgresWorkflowDefinitions,
    )
    from eshopi_agent.persistence.workflows.runs import PostgresWorkflowRuns
    from eshopi_agent.shared.conversation_views import Scope
    from eshopi_agent.workflows.definitions import parse_definition
    from eshopi_agent.workflows.manual import review_actions
    from eshopi_agent.workflows.skills import WORKFLOW_SKILLS
    from tests.fixtures.credential_store import scoped_store
    from tests.test_workflow_definitions import workflow_yaml

    with isolated_database(BASE) as (url, c, config):
        actor = populate(c)
        scope = Scope(actor, actor, 7)
        delivery = f"telegram:7:{actor}:1"
        workflow = parse_definition(workflow_yaml())
        actions = [
            action.model_dump(mode="json")
            for action in review_actions(workflow, WORKFLOW_SKILLS)
        ]
        c.exec_driver_sql(
            "INSERT INTO mutation_receipts(delivery_key) VALUES (%s)", (delivery,)
        )
        run = c.exec_driver_sql(
            "UPDATE workflow_runs SET manual_delivery_key=%s,approved_actions=%s RETURNING id",
            (delivery, json.dumps(actions)),
        ).scalar_one()
        c.commit()

        async def import_again() -> None:
            async with scoped_store(PostgresWorkflowDefinitions(url), url) as owner:
                assert (await owner.save_revision(scope, workflow)).revision == 1

        asyncio.run(import_again())
        command.upgrade(config, HEAD)
        with restricted_roles(c) as roles:

            async def replay() -> None:
                async with scoped_store(
                    PostgresWorkflowRuns(url), url, roles["bot"]
                ) as bot:
                    request = await bot.prepare(scope, "daily-report", 1)
                    assert request is not None
                    result = await bot.admit(scope, delivery, request)
                    assert (
                        result.outcome == "verified"
                        and result.run_id == run
                        and not result.created
                    )

            asyncio.run(replay())
        assert c.exec_driver_sql("SELECT count(*) FROM workflow_runs").scalar_one() == 1
