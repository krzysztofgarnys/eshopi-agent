import asyncio
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.persistence.workflows.definitions import PostgresWorkflowDefinitions
from eshopi_agent.persistence.workflows.runs import PostgresWorkflowRuns
from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.workflows.definitions import parse_definition
from tests.fixtures.credential_store import restricted_roles, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.test_workflow_definitions import workflow_yaml

SCOPE = Scope(4, 4, 7)
KEY = "telegram:7:4:31"
pytestmark = pytest.mark.postgres


def test_atomic_admission_replay_roles_and_pinned_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):
        connection.exec_driver_sql(
            "INSERT INTO mutation_receipts (delivery_key) VALUES ('telegram:7:4:32')"
        )
        connection.commit()

        async def verify() -> None:
            async with scoped_store(PostgresWorkflowDefinitions(url), url) as owner:
                first = await owner.save_revision(
                    SCOPE, parse_definition(workflow_yaml())
                )
                await owner.save_revision(
                    SCOPE,
                    parse_definition(
                        workflow_yaml().replace(b"name: Report", b"name: Changed")
                    ),
                )
            async with scoped_store(
                PostgresWorkflowRuns(url), url, roles["bot"]
            ) as store:
                catalog = await store.catalog(SCOPE)
                assert [revision.revision for revision in catalog[0].revisions] == [
                    1,
                    2,
                ]
                request = await store.prepare(SCOPE, first.slug, 1)
                other_revision = await store.prepare(SCOPE, first.slug, 2)
                assert request is not None and other_revision is not None
                assert (
                    await store.admit(SCOPE, "telegram:7:4:32", request)
                ).outcome == "denied"

                staged = asyncio.Event()
                overlapping_receipt = asyncio.Event()
                resume = asyncio.Event()
                entered = asyncio.Event()
                receipt_inserts = 0

                def watch_receipts(
                    _connection: object, _cursor: object, statement: str, *_args: object
                ) -> None:
                    nonlocal receipt_inserts
                    if statement.startswith("INSERT INTO mutation_receipts"):
                        receipt_inserts += 1
                        if receipt_inserts == 2:
                            overlapping_receipt.set()

                original = store._session.begin

                @asynccontextmanager
                async def begin() -> AsyncIterator[AsyncSession]:
                    first_call = not entered.is_set()
                    entered.set()
                    async with original() as session:
                        yield session
                        if first_call:
                            staged.set()
                            await resume.wait()
                    if first_call:
                        raise OperationalError(
                            "commit", None, OSError("test lost acknowledgment")
                        )

                event.listen(
                    store._engine.sync_engine, "before_cursor_execute", watch_receipts
                )
                try:
                    with monkeypatch.context() as patch:
                        patch.setattr(store._session, "begin", begin)
                        async with asyncio.TaskGroup() as group:
                            admission = group.create_task(
                                store.admit(SCOPE, KEY, request)
                            )
                            await asyncio.wait_for(staged.wait(), 5)
                            repeat = group.create_task(store.admit(SCOPE, KEY, request))
                            await asyncio.wait_for(overlapping_receipt.wait(), 5)
                            assert not repeat.done()
                            resume.set()
                        accepted, replayed = admission.result(), repeat.result()
                finally:
                    event.remove(
                        store._engine.sync_engine,
                        "before_cursor_execute",
                        watch_receipts,
                    )
                assert accepted.run_id is not None
                assert replayed.run_id == accepted.run_id
                assert (
                    await store.admit(SCOPE, KEY, other_revision)
                ).outcome == "denied"
                assert (
                    await store.admit(SCOPE, KEY, request)
                ).run_id == accepted.run_id
                view = await store.status(SCOPE, accepted.run_id)
                assert (
                    view is not None and view.revision == 1 and view.status == "queued"
                )
                assert [step.status for step in view.steps] == ["ready"]
                for foreign in (Scope(8, 8, 7), Scope(4, 8, 7), Scope(4, 4, 8)):
                    assert await store.catalog(foreign) == ()
                    assert await store.status(foreign, accepted.run_id) is None
                    assert (await store.admit(foreign, KEY, request)).run_id is None

                @asynccontextmanager
                async def abort() -> AsyncIterator[AsyncSession]:
                    async with original() as session:
                        yield session
                        raise OperationalError("commit", None, OSError("test rollback"))

                new_key = "telegram:7:4:33"
                with monkeypatch.context() as patch:
                    patch.setattr(store._session, "begin", abort)
                    assert (
                        await store.admit(SCOPE, new_key, request)
                    ).outcome == "unverified"
                independent = await store.admit(SCOPE, new_key, request)
                assert (
                    independent.run_id is not None
                    and independent.run_id != accepted.run_id
                )

        asyncio.run(
            verify(),
            loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
        )
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM workflow_runs"
            ).scalar_one()
            == 2
        )
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM workflow_step_runs"
            ).scalar_one()
            == 2
        )
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM mutation_receipts"
            ).scalar_one()
            == 3
        )


def test_scoped_parameters_admission_and_selection_validation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from eshopi_agent.bot.task_confirmation import Confirmation, Origin
    from eshopi_agent.bot.workflows import WorkflowCommands
    from tests.fixtures.workflow_v2 import SOURCE, Catalog, repeated

    catalog = Catalog(SCOPE)
    with (
        isolated_database() as (url, connection, _),
        restricted_roles(connection) as roles,
    ):

        async def verify() -> None:
            async with (
                scoped_store(PostgresWorkflowDefinitions(url), url) as owner,
                scoped_store(
                    PostgresWorkflowRuns(url, catalog.registry), url, roles["bot"]
                ) as runs,
            ):
                for source in [SOURCE] + [
                    repeated(second, reverse)
                    for second in (b"literal: 3", b"parameter: other")
                    for reverse in (True, False)
                ]:
                    await owner.save_revision(
                        SCOPE, parse_definition(source, catalog.registry)
                    )
                pair = (
                    repeated(b"parameter: other")
                    .replace(
                        b"steps:",
                        b"  backup: {type: string, required: true, min_length: 1, max_length: 32}\nsteps:",
                    )
                    .replace(b"parameter: mailbox", b"parameter: backup", 1)
                )
                await owner.save_revision(
                    SCOPE, parse_definition(pair, catalog.registry)
                )
                both = await runs.prepare(
                    SCOPE, "stock", 6, ["mailbox=shop", "backup=support", "limit=3"]
                )
                assert (
                    both
                    and both.approved_targets["select"]
                    != both.approved_targets["again"]
                )
                commands = WorkflowCommands(runs, Confirmation(lambda: 100))
                for bad in (
                    "",
                    "mailbox=shop mailbox=support",
                    "other=shop",
                    "mailbox=unsafe-private",
                    "mailbox=shop limit=02",
                    "mailbox=shop enabled=True",
                    "mailbox=shop limit=6",
                    "mailbox='shop'",
                    "mailbox=shop limit=",
                ):
                    assert await runs.prepare(SCOPE, "stock", 1, bad.split()) is None
                    reply = await commands.command(
                        Origin(SCOPE, KEY, 100), "/workflow_run stock@1 " + bad, 11
                    )
                    assert (
                        "unsafe-private" not in reply.text
                        and "/confirm" not in reply.text
                    )
                for revision in range(2, 6):
                    assert (
                        await runs.prepare(SCOPE, "stock", revision, ["mailbox=shop"])
                        is None
                    )
                    assert await runs.prepare(
                        SCOPE, "stock", revision, ["mailbox=shop", "limit=3"]
                    )
                first = await runs.prepare(
                    SCOPE, "stock", 1, ["mailbox=shop", "enabled=false"]
                )
                second = await runs.prepare(
                    SCOPE, "stock", 1, ["mailbox=support", "limit=4"]
                )
                assert (
                    first
                    and second
                    and first.effective_parameters
                    == {"mailbox": "shop", "limit": 2, "enabled": False}
                )
                assert "enabled" not in second.effective_parameters
                original = catalog.entries["shop"]
                catalog.entries["shop"] = catalog.entries["support"]
                assert (await runs.admit(SCOPE, KEY, first)).outcome == "denied"
                catalog.entries["shop"] = original
                begin = runs._session.begin

                @asynccontextmanager
                async def lost() -> AsyncIterator[AsyncSession]:
                    async with begin() as session:
                        yield session
                    raise OperationalError("commit", None, OSError())

                with monkeypatch.context() as patch:
                    patch.setattr(runs._session, "begin", lost)
                    accepted = await runs.admit(SCOPE, KEY, first)
                assert accepted.run_id
                del catalog.entries["shop"]
                assert (await runs.admit(SCOPE, KEY, first)).run_id == accepted.run_id
                assert (await runs.admit(SCOPE, KEY, second)).outcome == "denied"
                assert (await runs.admit(SCOPE, "telegram:7:4:32", second)).created

        asyncio.run(
            verify(),
            loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
        )
        assert connection.exec_driver_sql(
            "select effective_parameters->>'mailbox' from workflow_runs order by manual_delivery_key"
        ).scalars().all() == ["shop", "support"]
