"""Verify encrypted password imports and remove the old credential reference."""

import os

from sqlalchemy.engine import Connection

from alembic import op
from eshopi_agent.worker.credential_crypto import (
    KEY_ENV,
    Binding,
    CredentialCipher,
    CredentialError,
)

revision = "0005_credential_cutover"
down_revision = "0004_credential_store"
branch_labels = None
depends_on = None


def verify_imports(bind: Connection) -> None:
    accounts = bind.exec_driver_sql(
        """
        SELECT a.id, a.host, a.port, c.envelope_version, c.revision, c.ciphertext
        FROM email_accounts AS a
        LEFT JOIN credential_records AS c ON c.account_id = a.id AND c.integration = 'imap'
        """
    )
    pending = False
    cipher = None
    for account in accounts:
        if account.ciphertext is None:
            pending = True
            continue
        if cipher is None:
            cipher = CredentialCipher(os.environ.get(KEY_ENV, ""))
            check = bind.exec_driver_sql(
                "SELECT deployment_challenge, encryption_key_check FROM credential_key_checks WHERE id = 1"
            ).one_or_none()
            if check is None:
                raise CredentialError("missing_key_check")
            cipher.verify_key(check.deployment_challenge, check.encryption_key_check)
        cipher.decrypt(
            Binding("imap", account.id, account.host, account.port),
            account.envelope_version,
            account.revision,
            account.ciphertext,
        )
    if pending and os.environ.get("ESHOPI_ALLOW_PENDING_IMAP_IMPORTS") != "1":
        raise RuntimeError(
            "IMAP accounts still need password imports. Complete or explicitly accept them."
        )


def upgrade() -> None:
    op.execute("LOCK TABLE email_accounts IN ACCESS EXCLUSIVE MODE")
    op.execute("LOCK TABLE credential_records IN SHARE MODE")
    try:
        verify_imports(op.get_bind())
    except CredentialError:
        raise RuntimeError("Encrypted password import verification failed.") from None
    op.execute(
        """
        ALTER TABLE email_accounts
            DROP CONSTRAINT ck_email_account_identity,
            DROP COLUMN credential_ref,
            ADD CONSTRAINT ck_email_account_identity
                CHECK (port BETWEEN 1 AND 65535 AND authorization_generation > 0)
        """
    )


def downgrade() -> None:
    if (
        op.get_bind()
        .exec_driver_sql("SELECT EXISTS (SELECT 1 FROM email_accounts)")
        .scalar_one()
    ):
        raise RuntimeError(
            "Restore a separately secured legacy backup to roll back IMAP data."
        )
    op.execute(
        """
        ALTER TABLE email_accounts
            DROP CONSTRAINT ck_email_account_identity,
            ADD COLUMN credential_ref varchar(48) NOT NULL UNIQUE,
            ADD CONSTRAINT ck_email_account_identity CHECK (
                port BETWEEN 1 AND 65535 AND authorization_generation > 0
                AND credential_ref ~ '^[A-Z0-9_]+$'
            )
        """
    )
