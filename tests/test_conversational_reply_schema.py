import pytest
from sqlalchemy import inspect

from alembic import command
from tests.fixtures.credential_store import restricted_roles
from tests.fixtures.email_monitoring import isolated_database


@pytest.mark.postgres
def test_conversational_upgrade_is_additive_and_bot_only() -> None:
    with isolated_database("0008_ai_email_reply") as (_, connection, config):
        baseline = set(inspect(connection).get_table_names())
        connection.commit()
        command.upgrade(config, "0009_conversational_replies")
        assert set(inspect(connection).get_table_names()) - baseline == {
            "conversation_contexts",
            "conversation_views",
            "result_notifications",
        }
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM result_notifications"
            ).scalar_one()
            == 0
        )
        with restricted_roles(connection) as roles:
            results = connection.exec_driver_sql(
                "SELECT has_table_privilege(%s, 'result_notifications', 'INSERT'), "
                "has_table_privilege(%s, 'result_notifications', 'SELECT'), "
                "has_table_privilege(%s, 'conversation_views', 'SELECT')",
                (roles["bot"], roles["worker"], roles["credential_operator"]),
            ).one()
            assert tuple(results) == (True, False, False)
        command.upgrade(config, "head")
        command.check(config)
