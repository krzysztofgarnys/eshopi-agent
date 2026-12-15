from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from alembic import command
from tests.fixtures.email_monitoring import isolated_database

pytestmark = pytest.mark.postgres


def test_additive_schema_preserves_account_and_enforces_identity() -> None:
    with isolated_database("0003_email_monitoring") as (_, connection, config):
        account = uuid4()
        statement = (
            "INSERT INTO email_accounts (id, alias, host, port, login, credential_ref, "
            "enabled, authorization_generation) VALUES (%s,%s,'shop.example.test',993,%s,%s,false,7)"
        )
        connection.exec_driver_sql(statement, (account, "shop", "exact", "SHOP"))
        connection.commit()
        command.upgrade(config, "0004_credential_store")
        assert connection.exec_driver_sql(
            "SELECT id, login, authorization_generation FROM email_accounts"
        ).one() == (account, "exact", 7)
        with pytest.raises(IntegrityError), connection.begin_nested():
            connection.exec_driver_sql(statement, (uuid4(), "copy", "exact", "COPY"))
        connection.exec_driver_sql(statement, (uuid4(), "other", "Exact", "OTHER"))
        assert (
            connection.exec_driver_sql(
                "SELECT count(*) FROM credential_records"
            ).scalar_one()
            == 0
        )
