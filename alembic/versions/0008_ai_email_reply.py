"""Store scoped reply requests, drafts and links to the existing SMTP queue."""

from alembic import op

revision = "0008_ai_email_reply"
down_revision = "0007_smtp_email_sending"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE email_reply_ai_grants (
            id uuid PRIMARY KEY, actor_id bigint NOT NULL CHECK (actor_id > 0),
            chat_id bigint NOT NULL CHECK (chat_id > 0),
            bot_id bigint NOT NULL CHECK (bot_id > 0),
            account_id uuid NOT NULL,
            account_generation bigint NOT NULL CHECK (account_generation > 0),
            mailbox varchar(5) NOT NULL CHECK (mailbox = 'INBOX'),
            activated_at timestamptz NOT NULL, revoked_at timestamptz
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_email_reply_ai_active ON email_reply_ai_grants (actor_id, chat_id, bot_id, account_id, account_generation, mailbox)
            WHERE revoked_at IS NULL
    """)
    op.execute("""
        CREATE TABLE email_reply_operations (
            id uuid PRIMARY KEY, actor_id bigint NOT NULL CHECK (actor_id > 0),
            chat_id bigint NOT NULL CHECK (chat_id > 0),
            bot_id bigint NOT NULL CHECK (bot_id > 0),
            account_id uuid NOT NULL,
            account_generation bigint NOT NULL CHECK (account_generation > 0),
            mailbox varchar(5) NOT NULL CHECK (mailbox = 'INBOX'), task_id uuid NOT NULL, monitor_grant_id uuid NOT NULL,
            receipt_key varchar(71) NOT NULL UNIQUE REFERENCES mutation_receipts(delivery_key),
            kind varchar(10) NOT NULL CHECK (kind IN ('discover','draft','regenerate')),
            state varchar(10) NOT NULL CHECK (state IN ('queued','claimed','completed','failed','revoked','expired')),
            reply_ai_grant_id uuid REFERENCES email_reply_ai_grants(id),
            uidvalidity bigint CHECK (uidvalidity BETWEEN 1 AND 4294967295),
            uid bigint CHECK (uid BETWEEN 1 AND 4294967295),
            draft_id uuid, draft_revision bigint CHECK (draft_revision > 0),
            safe_reason varchar(40), created_at timestamptz NOT NULL,
            eligible_until timestamptz NOT NULL, settled_at timestamptz,
            claim_token uuid, lease_until timestamptz, model_dispatched_at timestamptz,
            CHECK ((kind = 'discover' AND uidvalidity IS NULL AND uid IS NULL AND reply_ai_grant_id IS NULL)
                OR (kind <> 'discover' AND uidvalidity IS NOT NULL AND uid IS NOT NULL AND reply_ai_grant_id IS NOT NULL)),
            CHECK ((state = 'claimed') = (claim_token IS NOT NULL) AND
                   (claim_token IS NULL) = (lease_until IS NULL)),
            CHECK ((kind = 'regenerate') = (draft_revision IS NOT NULL))
        )
    """)
    op.execute("""
        CREATE INDEX ix_email_reply_operation_claim ON email_reply_operations (created_at, id)
            WHERE state IN ('queued','claimed')
    """)
    op.execute("""
        CREATE INDEX ix_email_reply_operation_lease ON email_reply_operations (lease_until)
            WHERE state = 'claimed'
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_email_reply_operation_active ON email_reply_operations
            (actor_id, chat_id, bot_id, account_id, account_generation, mailbox, uidvalidity, uid) WHERE state IN ('queued','claimed') AND kind <> 'discover'
    """)
    op.execute("""
        CREATE TABLE email_reply_operation_inputs (
            operation_id uuid PRIMARY KEY REFERENCES email_reply_operations(id),
            language varchar(2) CHECK (language IN ('en','pl')),
            facts text[] NOT NULL CHECK (cardinality(facts) <= 5),
            instructions text NOT NULL CHECK (length(instructions) <= 400)
        )
    """)
    op.execute("""
        CREATE TABLE email_reply_message_refs (
            id uuid PRIMARY KEY, actor_id bigint NOT NULL CHECK (actor_id > 0),
            chat_id bigint NOT NULL CHECK (chat_id > 0),
            bot_id bigint NOT NULL CHECK (bot_id > 0),
            account_id uuid NOT NULL,
            account_generation bigint NOT NULL CHECK (account_generation > 0),
            mailbox varchar(5) NOT NULL CHECK (mailbox = 'INBOX'), task_id uuid NOT NULL, monitor_grant_id uuid NOT NULL, uidvalidity bigint NOT NULL CHECK (uidvalidity BETWEEN 1 AND 4294967295),
            uid bigint NOT NULL CHECK (uid BETWEEN 1 AND 4294967295),
            operation_id uuid NOT NULL REFERENCES email_reply_operations(id),
            received_at timestamptz NOT NULL, subject varchar(160) NOT NULL,
            expires_at timestamptz NOT NULL, UNIQUE (operation_id, uid)
        )
    """)
    op.execute("""
        CREATE INDEX ix_email_reply_reference_expiry ON email_reply_message_refs (expires_at)
    """)
    op.execute("""
        CREATE TABLE email_reply_drafts (
            id uuid PRIMARY KEY, actor_id bigint NOT NULL CHECK (actor_id > 0),
            chat_id bigint NOT NULL CHECK (chat_id > 0),
            bot_id bigint NOT NULL CHECK (bot_id > 0),
            account_id uuid NOT NULL,
            account_generation bigint NOT NULL CHECK (account_generation > 0),
            mailbox varchar(5) NOT NULL CHECK (mailbox = 'INBOX'), task_id uuid NOT NULL, monitor_grant_id uuid NOT NULL, uidvalidity bigint NOT NULL CHECK (uidvalidity BETWEEN 1 AND 4294967295),
            uid bigint NOT NULL CHECK (uid BETWEEN 1 AND 4294967295),
            reply_ai_grant_id uuid NOT NULL REFERENCES email_reply_ai_grants(id),
            revision bigint NOT NULL CHECK (revision > 0),
            state varchar(10) NOT NULL CHECK (state IN ('open','discarded','expired','queued')),
            safe_reason varchar(40), created_at timestamptz NOT NULL,
            updated_at timestamptz NOT NULL, expires_at timestamptz NOT NULL
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_email_reply_open_draft ON email_reply_drafts
            (actor_id, chat_id, bot_id, account_id, account_generation, mailbox, uidvalidity, uid) WHERE state = 'open'
    """)
    op.execute("""
        CREATE INDEX ix_email_reply_draft_expiry ON email_reply_drafts (expires_at) WHERE state = 'open'
    """)
    op.execute("""
        CREATE TABLE email_reply_draft_payloads (
            draft_id uuid PRIMARY KEY REFERENCES email_reply_drafts(id),
            body text NOT NULL, recipient varchar(254), subject text, in_reply_to text, "references" text[],
            CHECK ((in_reply_to IS NULL) = ("references" IS NULL)),
            CHECK ("references" IS NULL OR cardinality("references") BETWEEN 1 AND 10)
        )
    """)
    op.execute("""
        ALTER TABLE outbound_email_jobs ADD COLUMN reply_draft_id uuid UNIQUE REFERENCES email_reply_drafts(id)
    """)
    op.execute("""
        ALTER TABLE outbound_email_payloads ADD COLUMN in_reply_to text, ADD COLUMN "references" text[],
            ADD CONSTRAINT ck_outbound_reply_thread CHECK (
                (in_reply_to IS NULL AND "references" IS NULL) OR
                (in_reply_to IS NOT NULL AND "references" IS NOT NULL AND
                cardinality("references") BETWEEN 1 AND 10))
    """)


def downgrade() -> None:
    op.drop_constraint("ck_outbound_reply_thread", "outbound_email_payloads")
    op.drop_column("outbound_email_payloads", "references")
    op.drop_column("outbound_email_payloads", "in_reply_to")
    op.drop_column("outbound_email_jobs", "reply_draft_id")
    op.drop_table("email_reply_draft_payloads")
    op.drop_table("email_reply_drafts")
    op.drop_table("email_reply_message_refs")
    op.drop_table("email_reply_operation_inputs")
    op.drop_table("email_reply_operations")
    op.drop_table("email_reply_ai_grants")
