from uuid import uuid4

import pytest

from alembic import command
from eshopi_agent.persistence.email.accounts import PostgresEmailAccounts
from eshopi_agent.worker.credential_crypto import KEY_ENV, CredentialCipher
from tests.fixtures.credential_store import TEST_KEY, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.test_scheduled_repository import run

pytestmark = pytest.mark.postgres


def test_import_and_cutover_preserve_accounts_and_reject_unverified_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with isolated_database("0003_email_monitoring") as (url, connection, config):
        shop, support = uuid4(), uuid4()
        for account, alias in ((shop, "shop"), (support, "support")):
            connection.exec_driver_sql(
                "INSERT INTO email_accounts (id,alias,host,port,login,credential_ref,enabled,"
                "authorization_generation) VALUES (%s,%s,%s,993,'legacy-username',%s,true,4)",
                (account, alias, f"{alias}.example.test", alias.upper()),
            )
        task, grant, occurrence = uuid4(), uuid4(), uuid4()
        connection.exec_driver_sql(
            "INSERT INTO tasks (id,owner_id,task_type,name,frequency,interval_minutes,state,"
            "next_due_at,email_account_id) VALUES (%s,1,'email_monitor','Shop','interval',1,'enabled',now(),%s)",
            (task, shop),
        )
        connection.exec_driver_sql(
            "INSERT INTO reminder_delivery_grants (id,task_id,actor_id,bot_id,chat_id,action,"
            "authorized_at,email_account_id,account_generation) "
            "VALUES (%s,%s,1,2,1,'email_read_notify',now(),%s,4)",
            (grant, task, shop),
        )
        connection.exec_driver_sql(
            "INSERT INTO mailbox_sync_state (task_id,account_id,mailbox,uidvalidity,scanned_through,"
            "revision,updated_at) VALUES (%s,%s,'INBOX',7,42,3,now())",
            (task, shop),
        )
        connection.exec_driver_sql(
            "INSERT INTO scheduled_occurrences (id,task_id,task_type,grant_id,actor_id,due_at,status,"
            "updated_at) VALUES (%s,%s,'email_monitor',%s,1,now(),'delivered',now())",
            (occurrence, task, grant),
        )
        connection.exec_driver_sql(
            "INSERT INTO execution_attempts (occurrence_id,number,dispatch_token,started_at,status,"
            "finished_at,provider_reference) VALUES (%s,1,%s,now(),'delivered',now(),'12')",
            (occurrence, uuid4()),
        )
        connection.commit()
        command.upgrade(config, "0004_credential_store")

        async def import_shop() -> None:
            async with scoped_store(PostgresEmailAccounts(url), url) as accounts:
                target = await accounts.password_target("shop")
                assert target is not None and target.revision is None
                cipher = CredentialCipher(TEST_KEY)
                assert not await accounts.set_password(
                    target, "different", "test-password", cipher
                )
                assert await accounts.set_password(
                    target, "legacy-username", "test-password", cipher
                )
                assert not await accounts.set_password(
                    target, "legacy-username", "overwrite", cipher
                )

        run(import_shop())
        monkeypatch.delenv(KEY_ENV, raising=False)
        with pytest.raises(RuntimeError, match="verification failed"):
            command.upgrade(config, "head")
        monkeypatch.setenv(KEY_ENV, TEST_KEY)
        with pytest.raises(RuntimeError, match="still need password imports"):
            command.upgrade(config, "head")
        monkeypatch.setenv("ESHOPI_ALLOW_PENDING_IMAP_IMPORTS", "1")
        command.upgrade(config, "head")
        rows = connection.exec_driver_sql(
            "SELECT id, login, authorization_generation FROM email_accounts ORDER BY alias"
        )
        assert [tuple(row) for row in rows] == [
            (shop, "legacy-username", 4),
            (support, "legacy-username", 4),
        ]
        state = connection.exec_driver_sql(
            "SELECT t.email_account_id, g.id, g.account_generation, m.uidvalidity, "
            "m.scanned_through, o.status, x.provider_reference "
            "FROM tasks t JOIN reminder_delivery_grants g ON g.task_id=t.id "
            "JOIN mailbox_sync_state m ON m.task_id=t.id "
            "JOIN scheduled_occurrences o ON o.task_id=t.id "
            "JOIN execution_attempts x ON x.occurrence_id=o.id WHERE t.id=%s",
            (task,),
        ).one()
        assert tuple(state) == (shop, grant, 4, 7, 42, "delivered", "12")
        token = connection.exec_driver_sql(
            "SELECT ciphertext FROM credential_records"
        ).scalar_one()
        assert b"test-password" not in token
        assert not connection.exec_driver_sql(
            "SELECT EXISTS(SELECT 1 FROM information_schema.columns WHERE table_schema=current_schema() "
            "AND table_name='email_accounts' AND column_name='credential_ref')"
        ).scalar_one()
        connection.commit()
        with pytest.raises(RuntimeError, match="legacy backup"):
            command.downgrade(config, "0004_credential_store")
