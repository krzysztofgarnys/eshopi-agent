import asyncio

import pytest
from sqlalchemy import text

from eshopi_agent.persistence.email.accounts import PostgresEmailAccounts
from eshopi_agent.persistence.email.credentials import read_bound_password
from eshopi_agent.shared.email_accounts import AccountConfig
from eshopi_agent.worker.credential_crypto import CredentialCipher, CredentialError
from tests.fixtures.credential_store import TEST_KEY, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.test_scheduled_repository import run

pytestmark = pytest.mark.postgres


def test_password_update_conflicts_and_protected_account_fields() -> None:
    with isolated_database() as (url, connection, _):

        async def scenario() -> None:
            cipher = CredentialCipher(TEST_KEY)
            async with scoped_store(PostgresEmailAccounts(url), url) as accounts:
                config = AccountConfig.parse(
                    "shop", "SHOP.EXAMPLE.TEST.", None, "CaseSensitive"
                )
                with pytest.raises(CredentialError, match="invalid_password"):
                    await accounts.provision(config, "", cipher)
                assert await accounts.password_target("shop") is None
                assert await accounts.provision(config, "original-password", cipher)
                target = await accounts.password_target("shop")
                assert target is not None
                assert not await accounts.set_password(
                    target, "different", "denied", cipher
                )
                assert await accounts.set_password(
                    target, config.login, "latest-password", cipher
                )
                assert not await accounts.set_password(
                    target, config.login, "stale", cipher
                )
                next_target = await accounts.password_target("shop")
                assert next_target is not None and next_target.revision == 2
                assert (
                    sum(
                        await asyncio.gather(
                            accounts.set_password(
                                next_target, config.login, "candidate-a", cipher
                            ),
                            accounts.set_password(
                                next_target, config.login, "candidate-b", cipher
                            ),
                        )
                    )
                    == 1
                )
                async with accounts._session() as session:
                    assert await read_bound_password(
                        session, cipher, target.binding
                    ) in {
                        "candidate-a",
                        "candidate-b",
                    }

        run(scenario())
        assert (
            connection.execute(text("SELECT login FROM email_accounts")).scalar_one()
            == "CaseSensitive"
        )
        token = connection.execute(
            text("SELECT ciphertext FROM credential_records")
        ).scalar_one()
        assert b"candidate" not in token
