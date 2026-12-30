import asyncio
import sys
from pathlib import Path

import pytest

from eshopi_agent.persistence.workflows.definitions import PostgresWorkflowDefinitions
from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.workflow_admin import import_workflow
from eshopi_agent.workflows.definitions import DefinitionError, parse_definition
from tests.fixtures.credential_store import scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.test_workflow_definitions import workflow_yaml

SCOPE = Scope(4, 4, 7)
PROFILE = {
    "TELEGRAM_BOT_TOKEN": "7:fake-import-profile",
    "TELEGRAM_AUTHORIZED_USER_ID": "4",
}
pytestmark = pytest.mark.postgres


def test_import_concurrency_validation_and_restart(tmp_path: Path) -> None:
    with isolated_database() as (url, connection, _):

        async def verify() -> None:
            path = tmp_path / "workflow.yaml"
            path.write_bytes(workflow_yaml())
            async with scoped_store(PostgresWorkflowDefinitions(url), url) as store:
                for foreign in (Scope(8, 8, 7), Scope(4, 8, 7), Scope(4, 4, 8)):
                    with pytest.raises(DefinitionError, match="scope_denied"):
                        await import_workflow(path, foreign, PROFILE, store)
                path.write_bytes(workflow_yaml().replace(b"version: 1", b"version: 2"))
                with pytest.raises(DefinitionError):
                    await import_workflow(path, SCOPE, PROFILE, store)
                assert await store.load_revision(SCOPE, "daily-report", 1) is None
                path.write_bytes(workflow_yaml())
                first, same = await asyncio.gather(
                    import_workflow(path, SCOPE, PROFILE, store),
                    store.save_revision(
                        SCOPE,
                        parse_definition(
                            workflow_yaml().replace(
                                b"id: daily-report, name: Report",
                                b"name: Report, id: daily-report",
                            )
                        ),
                    ),
                )
                assert first == same
                assert first.revision == 1
                different = await asyncio.gather(
                    *(
                        store.save_revision(
                            SCOPE,
                            parse_definition(
                                workflow_yaml().replace(b"name: Report", replacement)
                            ),
                        )
                        for replacement in (b"name: Second", b"name: Third")
                    )
                )
                assert {result.revision for result in different} == {2, 3}
                assert {result.definition_id for result in different} == {
                    first.definition_id
                }
            path.unlink()

            async with scoped_store(PostgresWorkflowDefinitions(url), url) as restarted:
                names = set()
                for revision in (1, 2, 3):
                    record = await restarted.load_revision(
                        SCOPE, "daily-report", revision
                    )
                    assert record is not None
                    names.add(record.definition.workflow.name)
                assert names == {"Report", "Second", "Third"}
                assert (
                    await restarted.load_revision(Scope(4, 4, 99), "daily-report", 1)
                    is None
                )

        asyncio.run(
            verify(),
            loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
        )
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM workflow_definition_revisions"
            ).scalar_one()
            == 3
        )
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM workflow_runs"
            ).scalar_one()
            == 0
        )
