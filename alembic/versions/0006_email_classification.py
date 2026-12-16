"""Add separately authorized and durable email classification."""

from alembic import op

revision = "0006_email_classification"
down_revision = "0005_credential_cutover"
branch_labels = None
depends_on = None

_SCOPE = """
    actor_id > 0 AND bot_id > 0 AND chat_id > 0 AND (
        (action = 'send_reminder' AND email_account_id IS NULL AND account_generation IS NULL)
        OR (action IN (%s) AND email_account_id IS NOT NULL AND account_generation > 0
            AND account_generation IS NOT NULL)
    )
"""


def _scope(actions: str) -> None:
    op.drop_constraint("ck_reminder_delivery_grants_scope", "reminder_delivery_grants")
    op.create_check_constraint(
        "ck_reminder_delivery_grants_scope",
        "reminder_delivery_grants",
        _SCOPE % actions,
    )


def upgrade() -> None:
    _scope("'email_read_notify', 'email_classify_notify'")
    op.execute(
        "ALTER TABLE mail_notification_batches ADD COLUMN classification_grant_id uuid"
    )
    op.execute("""
        CREATE TABLE email_classifications (
            task_id uuid NOT NULL,
            account_id uuid NOT NULL REFERENCES email_accounts (id),
            uidvalidity bigint NOT NULL CHECK (uidvalidity BETWEEN 1 AND 4294967295),
            uid bigint NOT NULL CHECK (uid BETWEEN 1 AND 4294967295),
            batch_id uuid NOT NULL REFERENCES mail_notification_batches (id),
            status varchar(16) NOT NULL CHECK (status IN
                ('pending', 'submitting', 'classified', 'unclassified', 'canceled')),
            category varchar(20),
            reason varchar(40),
            summary varchar(240),
            summary_expires_at timestamptz,
            attempt_count integer NOT NULL CHECK (attempt_count BETWEEN 0 AND 3),
            first_attempt_at timestamptz,
            ready_at timestamptz,
            attempt_token uuid,
            finished_at timestamptz,
            PRIMARY KEY (task_id, account_id, uidvalidity, uid),
            CHECK ((status = 'classified') = (category IS NOT NULL)),
            CHECK (category IN ('important', 'requires_response', 'informational', 'spam')),
            CHECK ((summary IS NULL) = (summary_expires_at IS NULL)),
            CHECK (summary IS NULL OR (category IN ('important', 'requires_response')
                   AND category IS NOT NULL AND length(btrim(summary)) > 0)),
            CHECK ((finished_at IS NULL) = (status IN ('pending', 'submitting'))),
            CHECK ((attempt_token IS NOT NULL) = (status = 'submitting'))
        )
    """)
    op.execute(
        "CREATE INDEX ix_email_classifications_batch ON email_classifications (batch_id)"
    )
    op.execute("""
        CREATE INDEX ix_email_classifications_expiry ON email_classifications (summary_expires_at)
        WHERE summary IS NOT NULL
    """)
    op.execute("""
        DO $$ BEGIN
            IF current_schema() = 'public' AND EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = 'eshopi_worker'
            ) THEN
                REVOKE ALL ON public.email_classifications FROM PUBLIC;
                GRANT SELECT, INSERT, UPDATE ON public.email_classifications TO eshopi_worker;
            END IF;
        END $$
    """)


def downgrade() -> None:
    if (
        op.get_bind()
        .exec_driver_sql("""
        SELECT EXISTS (SELECT 1 FROM email_classifications)
            OR EXISTS (SELECT 1 FROM reminder_delivery_grants WHERE action = 'email_classify_notify')
    """)
        .scalar_one()
    ):
        raise RuntimeError("Classification history or active grants prevent downgrade.")
    op.drop_table("email_classifications")
    op.drop_column("mail_notification_batches", "classification_grant_id")
    _scope("'email_read_notify'")
