import pytest
from sqlalchemy import inspect, text

from alembic import command
from tests.fixtures.email_monitoring import isolated_database


@pytest.mark.postgres
def test_smtp_upgrade_preserves_existing_credential_envelopes() -> None:
    with isolated_database("0006_email_classification") as (_, connection, config):
        account = connection.scalar(
            text("""
            INSERT INTO email_accounts (id, alias, host, port, login, enabled,
                                        authorization_generation)
            VALUES (gen_random_uuid(), 'shop', 'imap.example.test', 993, 'shop', true, 1)
            RETURNING id
        """)
        )
        connection.execute(
            text("""
            INSERT INTO credential_records
                (integration, account_id, envelope_version, ciphertext, revision)
            VALUES ('imap', :account, 1, decode('abcd', 'hex'), 7)
        """),
            {"account": account},
        )
        connection.commit()
        command.upgrade(config, "head")
        tables = set(inspect(connection).get_table_names())
        assert {
            "email_smtp_profiles",
            "outbound_email_jobs",
            "outbound_email_payloads",
            "outbound_email_attempts",
        } <= tables
        assert connection.execute(
            text("""
            SELECT integration, revision, encode(ciphertext, 'hex')
            FROM credential_records WHERE account_id = :account
        """),
            {"account": account},
        ).one() == ("imap", 7, "abcd")
        assert connection.scalar(text("SELECT count(*) FROM email_smtp_profiles")) == 0
