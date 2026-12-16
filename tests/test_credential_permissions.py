from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import update
from sqlalchemy.exc import ProgrammingError

from eshopi_agent.bot.task_repository import PostgresTaskStore
from eshopi_agent.shared.rows import TaskRow
from eshopi_agent.shared.tasks import (
    Change,
    Definition,
    Frequency,
    OutcomeKind,
    ReminderScope,
    Schedule,
)
from eshopi_agent.worker.credential_crypto import CredentialCipher
from eshopi_agent.worker.email_accounts import AccountConfig, PostgresEmailAccounts
from eshopi_agent.worker.email_imap import MailboxSnapshot
from eshopi_agent.worker.execution import WorkerIdentity
from eshopi_agent.worker.repository import PostgresScheduledStore
from tests.fixtures.credential_store import TEST_KEY, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.test_scheduled_repository import run

pytestmark = pytest.mark.postgres


def test_restricted_roles_preserve_bot_confirmation_and_deny_private_fields() -> None:
    with isolated_database() as (url, connection, _):
        schema = connection.exec_driver_sql("SELECT current_schema()").scalar_one()
        suffix = uuid4().hex[:12]
        roles = {
            kind: f"credential_{kind}_{suffix}"
            for kind in ("bot", "worker", "credential_operator", "account_lock")
        }
        for role in roles.values():
            connection.exec_driver_sql(f"CREATE ROLE {role} NOLOGIN")
        # Apply the deployment grants to the isolated schema and unique test roles.
        grants = Path("docs/credential-store-grants.sql").read_text(encoding="utf-8")
        grants = grants.replace("BEGIN;", "").replace("COMMIT;", "")
        grants = grants.replace("SCHEMA public", f"SCHEMA {schema}").replace(
            "public.", f"{schema}."
        )
        for kind, role in roles.items():
            grants = grants.replace(f"eshopi_{kind}", role)
        connection.exec_driver_sql(grants)
        connection.commit()
        try:

            async def scenario() -> None:
                async with (
                    scoped_store(
                        PostgresEmailAccounts(url), url, roles["credential_operator"]
                    ) as accounts,
                    scoped_store(PostgresTaskStore(url), url, roles["bot"]) as bot,
                ):
                    assert await accounts.provision(
                        AccountConfig.parse(
                            "shop", "shop.example.test", None, "sensitive-login"
                        ),
                        "sensitive-password",
                        CredentialCipher(TEST_KEY),
                    )
                    assert await accounts.set_enabled("shop", False)
                    assert await accounts.set_enabled("shop", True)
                    account = await bot.email_account("shop")
                    assert account is not None
                    scope = ReminderScope(1, 2, 1, account)
                    outcome = await bot.create(
                        1,
                        "permission-create",
                        Definition(
                            "shop", "", Schedule(Frequency.INTERVAL, 1), account
                        ),
                        scope=scope,
                    )
                    assert (
                        outcome.kind == OutcomeKind.CREATED
                        and outcome.task_id is not None
                    )
                    assert len((await bot.list(1, None)).tasks) == 1
                    async with scoped_store(
                        PostgresScheduledStore(url, CredentialCipher(TEST_KEY)),
                        url,
                        roles["worker"],
                    ) as worker:
                        async with worker._session.begin() as session:
                            await session.execute(
                                update(TaskRow)
                                .where(TaskRow.id == outcome.task_id)
                                .values(
                                    next_due_at=datetime.now(UTC) - timedelta(seconds=2)
                                )
                            )
                        identity = WorkerIdentity(1, 2)
                        assert await worker.materialize(identity) == 1
                        claim = await worker.claim(identity)
                        assert claim is not None
                        permit = await worker.prepare_email_read(claim, identity)
                        assert (
                            permit is not None
                            and permit.password == "sensitive-password"
                        )
                        await worker.finish_email_read(
                            claim, identity, permit, MailboxSnapshot(7, 42)
                        )
                    assert (
                        await bot.change(
                            1, "permission-pause", outcome.task_id, Change.PAUSE
                        )
                    ).kind == OutcomeKind.UPDATED

            run(scenario())
            # Every attempt uses a new savepoint so a denial cannot mask another permission.
            for query in (
                "SELECT login FROM email_accounts",
                "UPDATE email_accounts SET login = 'changed'",
                "SELECT ciphertext FROM credential_records",
                "UPDATE credential_records SET ciphertext = ciphertext",
                "SELECT encryption_key_check FROM credential_key_checks",
                "SELECT summary FROM email_classifications",
            ):
                with pytest.raises(ProgrammingError), connection.begin_nested():
                    connection.exec_driver_sql(f"SET LOCAL ROLE {roles['bot']}")
                    connection.exec_driver_sql(query)
            with pytest.raises(ProgrammingError), connection.begin_nested():
                connection.exec_driver_sql(
                    f"SET LOCAL ROLE {roles['credential_operator']}"
                )
                connection.exec_driver_sql("SELECT * FROM lock_email_account(NULL)")
            with pytest.raises(ProgrammingError), connection.begin_nested():
                connection.exec_driver_sql(
                    f"SET LOCAL ROLE {roles['credential_operator']}"
                )
                connection.exec_driver_sql("SELECT summary FROM email_classifications")
            with pytest.raises(ProgrammingError), connection.begin_nested():
                connection.exec_driver_sql(f"SET LOCAL ROLE {roles['worker']}")
                connection.exec_driver_sql("UPDATE email_accounts SET id = id")
        finally:
            connection.rollback()
            for role in roles.values():
                connection.exec_driver_sql(f"DROP OWNED BY {role}")
                connection.exec_driver_sql(f"DROP ROLE {role}")
            connection.commit()
