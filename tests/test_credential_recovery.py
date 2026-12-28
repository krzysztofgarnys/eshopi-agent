import asyncio
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet

from eshopi_agent.persistence.email.accounts import PostgresEmailAccounts
from eshopi_agent.persistence.email.credentials import (
    read_bound_password,
    verify_credential_key,
)
from eshopi_agent.shared.email_accounts import AccountConfig
from eshopi_agent.worker.credential_crypto import (
    Binding,
    CredentialCipher,
    CredentialError,
)
from tests.fixtures.credential_store import TEST_KEY, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.test_scheduled_repository import run

pytestmark = pytest.mark.postgres


def test_restore_needs_the_original_external_key() -> None:
    with isolated_database() as (_, original, _):
        cipher = CredentialCipher(TEST_KEY)
        account, challenge = uuid4(), uuid4()
        binding = Binding("imap", account, "shop.example.test", 993)
        original.exec_driver_sql(
            "INSERT INTO email_accounts (id,alias,host,port,login,enabled,authorization_generation) "
            "VALUES (%s,'shop','shop.example.test',993,'username',false,8)",
            (account,),
        )
        original.exec_driver_sql(
            "INSERT INTO credential_key_checks VALUES (1,%s,%s)",
            (cipher.key_check(challenge), challenge),
        )
        original.exec_driver_sql(
            "INSERT INTO credential_records VALUES ('imap',%s,1,%s,1)",
            (account, cipher.encrypt(binding, 1, "restored-password")),
        )
        backup = {
            table: [
                tuple(row) for row in original.exec_driver_sql(f"SELECT * FROM {table}")
            ]
            for table in (
                "email_accounts",
                "credential_key_checks",
                "credential_records",
            )
        }
    with isolated_database() as (url, restored, _):
        for table, rows in backup.items():
            for row in rows:
                markers = ",".join(["%s"] * len(row))
                restored.exec_driver_sql(f"INSERT INTO {table} VALUES ({markers})", row)
        restored.commit()

        async def scenario() -> None:
            async with scoped_store(PostgresEmailAccounts(url), url) as accounts:
                async with accounts._session() as session:
                    assert (
                        await read_bound_password(session, cipher, binding)
                        == "restored-password"
                    )
                    wrong = CredentialCipher(Fernet.generate_key().decode("ascii"))
                    with pytest.raises(CredentialError, match="invalid_key"):
                        await read_bound_password(session, wrong, binding)
                    with pytest.raises(CredentialError, match="invalid_key"):
                        await verify_credential_key(session, wrong, initialize=True)
                    with pytest.raises(CredentialError, match="invalid_key"):
                        CredentialCipher("")
            restored.exec_driver_sql("DELETE FROM credential_key_checks")
            restored.commit()
            async with scoped_store(PostgresEmailAccounts(url), url) as accounts:
                async with accounts._session() as session:
                    with pytest.raises(CredentialError, match="missing_key_check"):
                        await verify_credential_key(session, cipher, initialize=True)

        run(scenario())


def test_first_writers_cannot_initialize_with_different_keys() -> None:
    with isolated_database() as (url, connection, _):

        async def attempt(alias: str, cipher: CredentialCipher) -> bool:
            async with scoped_store(PostgresEmailAccounts(url), url) as store:
                try:
                    return await store.provision(
                        AccountConfig.parse(
                            alias, f"{alias}.example.test", None, "username"
                        ),
                        "test-password",
                        cipher,
                    )
                except CredentialError as error:
                    assert str(error) == "invalid_key"
                    return False

        async def scenario() -> None:
            assert (
                sum(
                    await asyncio.gather(
                        attempt("shop", CredentialCipher(TEST_KEY)),
                        attempt(
                            "support",
                            CredentialCipher(Fernet.generate_key().decode("ascii")),
                        ),
                    )
                )
                == 1
            )

        run(scenario())
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM email_accounts"
            ).scalar_one()
            == 1
        )
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM credential_key_checks"
            ).scalar_one()
            == 1
        )
