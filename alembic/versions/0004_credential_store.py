"""Add the password store and private, scoped account locking interface."""

from alembic import op

revision = "0004_credential_store"
down_revision = "0003_email_monitoring"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE credential_records (
            integration varchar(32) NOT NULL,
            account_id uuid NOT NULL REFERENCES email_accounts (id),
            envelope_version integer NOT NULL CHECK (envelope_version > 0),
            ciphertext bytea NOT NULL,
            revision bigint NOT NULL CHECK (revision > 0),
            PRIMARY KEY (integration, account_id)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE credential_key_checks (
            id integer PRIMARY KEY CHECK (id = 1),
            encryption_key_check bytea NOT NULL,
            deployment_challenge uuid NOT NULL
        )
        """
    )
    bind = op.get_bind()
    schema = bind.dialect.identifier_preparer.quote_schema(
        bind.exec_driver_sql("SELECT current_schema()").scalar_one()
    )
    body_schema = schema.replace("'", "''")
    op.execute(
        f"""
        CREATE FUNCTION {schema}.lock_email_account(account uuid)
        RETURNS TABLE(id uuid, alias varchar, enabled boolean, authorization_generation bigint)
        LANGUAGE sql SECURITY INVOKER SET search_path = pg_catalog
        AS 'SELECT a.id, a.alias, a.enabled, a.authorization_generation
            FROM {body_schema}.email_accounts AS a WHERE a.id = account FOR UPDATE'
        """
    )
    op.execute(f"REVOKE ALL ON FUNCTION {schema}.lock_email_account(uuid) FROM PUBLIC")


def downgrade() -> None:
    if (
        op.get_bind()
        .exec_driver_sql("SELECT EXISTS (SELECT 1 FROM credential_records)")
        .scalar_one()
    ):
        raise RuntimeError(
            "Encrypted password records require a protected backup before downgrade."
        )
    op.execute("DROP FUNCTION lock_email_account(uuid)")
    op.execute("DROP TABLE credential_key_checks")
    op.execute("DROP TABLE credential_records")
