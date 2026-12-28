import pytest
from sqlalchemy import inspect, text

from alembic import command
from eshopi_agent.bot.tools import Scope
from eshopi_agent.persistence.email.outbound_execution import PostgresOutboundWorker
from eshopi_agent.shared.outbound_email import EmailState
from tests.fixtures.credential_store import scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.fixtures.outbound_email import configured_queue
from tests.test_scheduled_repository import run


@pytest.mark.postgres
def test_reply_migration_preserves_an_existing_manual_delivery() -> None:
    with isolated_database("0007_smtp_email_sending") as (url, connection, config):
        scope = Scope(100, 101, 102)

        async def scenario() -> None:
            async with configured_queue(url) as (queue, email, cipher):
                result = await queue.enqueue(scope, "telegram:102:101:1", email)
                assert result.id is not None
                command.upgrade(config, "head")
                async with scoped_store(PostgresOutboundWorker(url), url) as worker:
                    claim = await worker.claim(scope.actor, scope.bot)
                    assert claim is not None and claim.id == result.id
                    prepared = await worker.prepare(claim, cipher)
                    assert prepared is not None and prepared.content == email.content
                    assert await worker.permit(claim)
                    assert await worker.finish(claim, "accepted", permitted=True)
                status = (await queue.status(scope, result.id)).status
                assert status is not None and status.state == EmailState.ACCEPTED

        run(scenario())
        assert {
            "email_reply_drafts",
            "email_reply_ai_grants",
            "email_reply_operations",
        } <= set(inspect(connection).get_table_names())
        assert (
            connection.scalar(text("SELECT count(*) FROM email_reply_ai_grants")) == 0
        )
        for table in ("email_classifications", "email_reply_operations"):
            columns = {
                column["name"]: column
                for column in inspect(connection).get_columns(table)
            }
            assert columns["model_id"]["nullable"]
            assert columns["model_duration_ms"]["nullable"]
        assert inspect(connection).get_pk_constraint("email_draft_feedback")[
            "constrained_columns"
        ] == ["draft_id", "draft_revision"]
