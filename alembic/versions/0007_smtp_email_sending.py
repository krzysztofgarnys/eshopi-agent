"""Add optional SMTP profiles and a durable one-time outbound queue."""

from alembic import op

revision = "0007_smtp_email_sending"
down_revision = "0006_email_classification"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE email_smtp_profiles (
            account_id uuid PRIMARY KEY REFERENCES email_accounts (id),
            host varchar(253) NOT NULL,
            port integer NOT NULL CHECK (port BETWEEN 1 AND 65535),
            tls_mode varchar(12) NOT NULL CHECK (tls_mode IN ('implicit-tls','starttls')),
            from_address varchar(254) NOT NULL,
            login varchar(254) NOT NULL,
            credential_mode varchar(8) NOT NULL CHECK (credential_mode IN ('shared','separate')),
            enabled boolean NOT NULL,
            revision bigint NOT NULL CHECK (revision > 0),
            credential_revision bigint NOT NULL CHECK (credential_revision > 0)
        )
    """)
    op.execute("""
        CREATE TABLE outbound_email_jobs (
            id uuid PRIMARY KEY,
            receipt_key varchar(71) NOT NULL UNIQUE REFERENCES mutation_receipts (delivery_key),
            actor_id bigint NOT NULL CHECK (actor_id > 0),
            chat_id bigint NOT NULL CHECK (chat_id > 0),
            bot_id bigint NOT NULL CHECK (bot_id > 0),
            account_id uuid NOT NULL REFERENCES email_accounts (id),
            account_generation bigint NOT NULL CHECK (account_generation > 0),
            profile_revision bigint NOT NULL CHECK (profile_revision > 0),
            credential_revision bigint NOT NULL CHECK (credential_revision > 0),
            state varchar(12) NOT NULL CHECK (state IN
                ('queued','claimed','permitted','accepted','failed','expired','revoked','uncertain')),
            safe_reason varchar(40),
            created_at timestamptz NOT NULL,
            eligible_until timestamptz NOT NULL,
            updated_at timestamptz NOT NULL,
            settled_at timestamptz,
            claim_token uuid,
            lease_until timestamptz,
            CHECK ((settled_at IS NULL) = (state IN ('queued','claimed','permitted'))),
            CHECK ((claim_token IS NOT NULL) = (state IN ('claimed','permitted'))),
            CHECK ((lease_until IS NOT NULL) = (claim_token IS NOT NULL))
        )
    """)
    op.execute("""
        CREATE TABLE outbound_email_payloads (
            job_id uuid PRIMARY KEY REFERENCES outbound_email_jobs (id),
            from_address varchar(254) NOT NULL,
            recipients varchar(254)[] NOT NULL CHECK (cardinality(recipients) BETWEEN 1 AND 5),
            subject varchar(512) NOT NULL,
            body text NOT NULL CHECK (length(body) BETWEEN 1 AND 4096)
        )
    """)
    op.execute("""
        CREATE TABLE outbound_email_attempts (
            job_id uuid NOT NULL REFERENCES outbound_email_jobs (id),
            attempt_number integer NOT NULL CHECK (attempt_number > 0),
            claim_token uuid NOT NULL UNIQUE,
            phase varchar(12) NOT NULL CHECK (phase IN ('claimed','permitted','settled','interrupted')),
            started_at timestamptz NOT NULL,
            finished_at timestamptz,
            data_permitted_at timestamptz,
            safe_reason varchar(40),
            PRIMARY KEY (job_id, attempt_number),
            CHECK ((finished_at IS NULL) = (phase IN ('claimed','permitted'))),
            CHECK (phase <> 'permitted' OR data_permitted_at IS NOT NULL)
        )
    """)
    op.execute("""
        CREATE INDEX ix_outbound_eligible ON outbound_email_jobs (eligible_until, id)
        WHERE state IN ('queued','claimed')
    """)
    op.execute("""
        CREATE INDEX ix_outbound_lease ON outbound_email_jobs (lease_until, id)
        WHERE state IN ('claimed','permitted')
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_outbound_data_permit ON outbound_email_attempts (job_id)
        WHERE data_permitted_at IS NOT NULL
    """)


def downgrade() -> None:
    if (
        op.get_bind()
        .exec_driver_sql("""
        SELECT EXISTS (SELECT 1 FROM outbound_email_jobs)
            OR EXISTS (SELECT 1 FROM email_smtp_profiles)
            OR EXISTS (SELECT 1 FROM credential_records WHERE integration = 'smtp')
    """)
        .scalar_one()
    ):
        raise RuntimeError(
            "SMTP profiles, credentials or delivery history prevent downgrade."
        )
    op.drop_table("outbound_email_attempts")
    op.drop_table("outbound_email_payloads")
    op.drop_table("outbound_email_jobs")
    op.drop_table("email_smtp_profiles")
