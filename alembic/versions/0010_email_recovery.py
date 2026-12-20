"""Persist ongoing mail recovery and its notification sources."""

from alembic import op

revision = "0010_email_recovery"
down_revision = "0009_conversational_replies"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE INDEX ix_mail_batches_deferred_classification
        ON mail_notification_batches (task_id, classification_grant_id, uidvalidity, scan_from)
        WHERE status = 'delivered' AND classification_grant_id IS NOT NULL
    """)
    op.execute("""
        CREATE TABLE email_recovery_episodes (
            id uuid PRIMARY KEY,
            occurrence_id uuid,
            task_id uuid NOT NULL,
            account_id uuid NOT NULL,
            grant_id uuid NOT NULL,
            account_generation bigint NOT NULL,
            actor_id bigint NOT NULL,
            bot_id bigint NOT NULL,
            chat_id bigint NOT NULL,
            operation varchar(16) NOT NULL,
            state varchar(12) NOT NULL,
            safe_reason varchar(40) NOT NULL,
            failure_count bigint NOT NULL,
            retry_count bigint NOT NULL,
            first_failed_at timestamptz NOT NULL,
            last_failed_at timestamptz NOT NULL,
            next_retry_at timestamptz,
            recovered_at timestamptz,
            closed_at timestamptz,
            claim_token uuid,
            lease_until timestamptz,
            CONSTRAINT ck_email_recovery_scope CHECK (
                account_generation > 0 AND actor_id > 0 AND bot_id > 0 AND chat_id > 0
            ),
            CONSTRAINT ck_email_recovery_operation CHECK (
                operation IN ('imap', 'classification') AND
                (operation = 'imap') = (occurrence_id IS NOT NULL)
            ),
            CONSTRAINT ck_email_recovery_state CHECK (
                state IN ('active', 'recovered', 'stopped') AND
                (state = 'active') = (next_retry_at IS NOT NULL) AND
                (state = 'active') = (closed_at IS NULL) AND
                (state = 'recovered') = (recovered_at IS NOT NULL) AND
                (recovered_at IS NULL OR recovered_at = closed_at) AND
                first_failed_at <= last_failed_at AND
                (closed_at IS NULL OR closed_at >= last_failed_at) AND
                failure_count >= 0 AND retry_count >= 0 AND
                (state = 'stopped' OR failure_count > 0)
            ),
            CONSTRAINT ck_email_recovery_claim CHECK (
                (claim_token IS NULL) = (lease_until IS NULL) AND
                (claim_token IS NULL OR (state = 'active' AND operation = 'classification'))
            )
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_email_recovery_active ON email_recovery_episodes (task_id, operation)
        WHERE state = 'active'
    """)
    op.execute("""
        CREATE INDEX ix_email_recovery_due ON email_recovery_episodes (actor_id, bot_id, next_retry_at)
        WHERE state = 'active' AND operation = 'classification'
    """)
    op.execute("""
        CREATE INDEX ix_email_recovery_binding ON email_recovery_episodes (task_id, grant_id, operation)
    """)
    op.drop_constraint(
        "ck_result_notification_source", "result_notifications", type_="check"
    )
    op.create_check_constraint(
        "ck_result_notification_source",
        "result_notifications",
        "source_kind IN ('reply_operation','reply_delivery','recovery_ongoing','recovery_success') "
        "AND locale IN ('en','pl')",
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM result_notifications WHERE source_kind IN ('recovery_ongoing','recovery_success')"
    )
    op.drop_constraint(
        "ck_result_notification_source", "result_notifications", type_="check"
    )
    op.create_check_constraint(
        "ck_result_notification_source",
        "result_notifications",
        "source_kind IN ('reply_operation','reply_delivery') AND locale IN ('en','pl')",
    )
    op.drop_table("email_recovery_episodes")
    op.drop_index(
        "ix_mail_batches_deferred_classification",
        table_name="mail_notification_batches",
    )
