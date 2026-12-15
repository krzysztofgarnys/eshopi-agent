from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from alembic import command
from tests.fixtures.email_monitoring import isolated_database

pytestmark = pytest.mark.postgres


def test_email_migration_preserves_reminder_and_protects_accounts() -> None:
    with isolated_database("0002_scheduled_reminders") as (_, connection, config):
        task, grant, occurrence = uuid4(), uuid4(), uuid4()
        connection.exec_driver_sql(
            "INSERT INTO tasks (id,owner_id,task_type,name,reminder_text,frequency,"
            "interval_minutes,state,next_due_at) "
            "VALUES (%s,1,'reminder','Stock','Check inventory','interval',1,'enabled',now())",
            (task,),
        )
        connection.exec_driver_sql(
            "INSERT INTO reminder_delivery_grants "
            "(id,task_id,actor_id,bot_id,chat_id,action,authorized_at) "
            "VALUES (%s,%s,1,2,1,'send_reminder',now())",
            (grant, task),
        )
        connection.exec_driver_sql(
            "INSERT INTO scheduled_occurrences "
            "(id,task_id,task_type,grant_id,actor_id,due_at,status,updated_at) "
            "VALUES (%s,%s,'reminder',%s,1,now(),'delivered',now())",
            (occurrence, task, grant),
        )
        connection.exec_driver_sql(
            "INSERT INTO execution_attempts "
            "(occurrence_id,number,dispatch_token,started_at,status,finished_at,provider_reference) "
            "VALUES (%s,1,%s,now(),'delivered',now(),'12')",
            (occurrence, uuid4()),
        )
        connection.exec_driver_sql("INSERT INTO mutation_receipts VALUES ('fixture')")
        connection.commit()
        command.upgrade(config, "0003_email_monitoring")
        for table in (
            "tasks",
            "reminder_delivery_grants",
            "scheduled_occurrences",
            "execution_attempts",
            "mutation_receipts",
        ):
            assert (
                connection.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar_one()
                == 1
            )
        account_sql = (
            "INSERT INTO email_accounts (id,alias,host,port,login,credential_ref,enabled,"
            "authorization_generation) VALUES (%s,%s,%s,993,'user',%s,false,1)"
        )
        connection.exec_driver_sql(
            account_sql, (uuid4(), "shop", "shop.example.test", "SHOP")
        )
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.exec_driver_sql(
                account_sql, (uuid4(), "other", "shop.example.test", "OTHER")
            )
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.exec_driver_sql(
                account_sql, (uuid4(), "other", "other.example.test", "SHOP")
            )
        connection.commit()
        with pytest.raises(RuntimeError, match="email data"):
            command.downgrade(config, "0002_scheduled_reminders")
