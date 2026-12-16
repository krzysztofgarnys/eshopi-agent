from uuid import uuid4

import pytest

from alembic import command
from tests.fixtures.email_monitoring import isolated_database

pytestmark = pytest.mark.postgres


def test_additive_schema_preserves_count_only_grants_and_downgrades_empty() -> None:
    with isolated_database("0005_credential_cutover") as (_, connection, config):
        account, task, grant = uuid4(), uuid4(), uuid4()
        connection.exec_driver_sql(
            "INSERT INTO email_accounts (id,alias,host,port,login,enabled,authorization_generation) "
            "VALUES (%s,'shop','shop.example.test',993,'fixture',true,1)",
            (account,),
        )
        connection.exec_driver_sql(
            "INSERT INTO tasks (id,owner_id,task_type,name,frequency,interval_minutes,state,email_account_id) "
            "VALUES (%s,1,'email_monitor','shop','interval',1,'enabled',%s)",
            (task, account),
        )
        connection.exec_driver_sql(
            "INSERT INTO reminder_delivery_grants "
            "(id,task_id,actor_id,bot_id,chat_id,action,authorized_at,email_account_id,account_generation) "
            "VALUES (%s,%s,1,2,1,'email_read_notify',now(),%s,1)",
            (grant, task, account),
        )
        connection.commit()
        command.upgrade(config, "head")
        assert (
            connection.exec_driver_sql(
                "SELECT action FROM reminder_delivery_grants"
            ).scalar_one()
            == "email_read_notify"
        )
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM email_classifications"
            ).scalar_one()
            == 0
        )
        connection.commit()
        command.downgrade(config, "0005_credential_cutover")
