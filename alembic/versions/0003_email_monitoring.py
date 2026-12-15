"""Add recurring email monitoring without changing existing reminder data."""

from sqlalchemy import text

from alembic import op

revision = "0003_email_monitoring"
down_revision = "0002_scheduled_reminders"


_UPGRADE = (
    """
    CREATE TABLE email_accounts (
    id UUID NOT NULL,
    alias VARCHAR(32) NOT NULL,
    host VARCHAR(253) NOT NULL,
    port INTEGER NOT NULL,
    login VARCHAR(254) NOT NULL,
    credential_ref VARCHAR(48) NOT NULL,
    enabled BOOLEAN NOT NULL,
    authorization_generation BIGINT NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_email_account_address UNIQUE (host, port, login),
    CONSTRAINT ck_email_account_identity CHECK (port BETWEEN 1 AND 65535 AND authorization_generation > 0 AND credential_ref ~ '^[A-Z0-9_]+$'),
    UNIQUE (alias),
    UNIQUE (credential_ref)
    )
    """,
    """
    ALTER TABLE tasks DROP CONSTRAINT ck_tasks_type, DROP CONSTRAINT ck_tasks_text, ALTER COLUMN reminder_text DROP NOT NULL, ALTER COLUMN task_type TYPE VARCHAR(16), ADD COLUMN email_account_id UUID CONSTRAINT fk_tasks_email_account REFERENCES email_accounts(id)
    """,
    """
    ALTER TABLE reminder_delivery_grants DROP CONSTRAINT ck_reminder_delivery_grants_scope, ADD COLUMN email_account_id UUID CONSTRAINT fk_delivery_grants_email_account REFERENCES email_accounts(id), ADD COLUMN account_generation BIGINT
    """,
    """
    ALTER TABLE scheduled_occurrences DROP CONSTRAINT ck_scheduled_occurrences_status, DROP CONSTRAINT ck_scheduled_occurrences_reason
    """,
    """
    ALTER TABLE tasks ADD CONSTRAINT ck_tasks_type CHECK ((task_type = 'reminder' AND email_account_id IS NULL AND reminder_text IS NOT NULL AND length(btrim(reminder_text)) > 0) OR (task_type = 'email_monitor' AND email_account_id IS NOT NULL AND reminder_text IS NULL))
    """,
    """
    CREATE UNIQUE INDEX ix_tasks_enabled_email_account ON tasks (email_account_id) WHERE task_type = 'email_monitor' AND state = 'enabled'
    """,
    """
    ALTER TABLE reminder_delivery_grants ADD CONSTRAINT ck_reminder_delivery_grants_scope CHECK (actor_id > 0 AND bot_id > 0 AND chat_id > 0 AND ((action = 'send_reminder' AND email_account_id IS NULL AND account_generation IS NULL) OR (action = 'email_read_notify' AND email_account_id IS NOT NULL AND account_generation IS NOT NULL AND account_generation > 0)))
    """,
    """
    ALTER TABLE scheduled_occurrences ADD CONSTRAINT ck_scheduled_occurrences_status CHECK (status IN ('ready', 'claimed', 'dispatching', 'retry_wait', 'delivered', 'failed', 'canceled', 'missed', 'review_required', 'completed'))
    """,
    """
    ALTER TABLE scheduled_occurrences ADD CONSTRAINT ck_scheduled_occurrences_reason CHECK ((reason IS NOT NULL) = (status IN ('failed', 'canceled', 'missed', 'review_required', 'completed')))
    """,
    """
    CREATE TABLE mailbox_sync_state (
    task_id UUID NOT NULL,
    account_id UUID NOT NULL,
    mailbox VARCHAR(8) NOT NULL,
    uidvalidity BIGINT NOT NULL,
    scanned_through BIGINT NOT NULL,
    revision BIGINT NOT NULL,
    observed_uidvalidity BIGINT,
    reset_uidvalidity BIGINT,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (task_id),
    CONSTRAINT ck_mailbox_sync_cursor CHECK (mailbox = 'INBOX' AND revision > 0 AND uidvalidity BETWEEN 1 AND 4294967295 AND scanned_through BETWEEN 0 AND 4294967295 AND (observed_uidvalidity IS NULL OR observed_uidvalidity BETWEEN 1 AND 4294967295) AND (reset_uidvalidity IS NULL OR (observed_uidvalidity IS NOT NULL AND reset_uidvalidity = observed_uidvalidity))),
    FOREIGN KEY(task_id) REFERENCES tasks (id) ON DELETE CASCADE,
    FOREIGN KEY(account_id) REFERENCES email_accounts (id)
    )
    """,
    """
    CREATE TABLE mail_notification_batches (
    id UUID NOT NULL,
    task_id UUID NOT NULL,
    account_id UUID NOT NULL,
    originating_occurrence_id UUID NOT NULL,
    uidvalidity BIGINT NOT NULL,
    scan_from BIGINT NOT NULL,
    scan_through BIGINT NOT NULL,
    message_count SMALLINT NOT NULL,
    pending_uids BIGINT[],
    status VARCHAR(16) NOT NULL,
    first_dispatch_at TIMESTAMP WITH TIME ZONE,
    ready_at TIMESTAMP WITH TIME ZONE,
    attempt_count SMALLINT NOT NULL,
    reason VARCHAR(40),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_mail_batch_bounds CHECK (uidvalidity BETWEEN 1 AND 4294967295 AND scan_from BETWEEN 1 AND scan_through AND scan_through <= 4294967295 AND scan_through - scan_from < 256 AND message_count BETWEEN 1 AND scan_through - scan_from + 1 AND attempt_count BETWEEN 0 AND 3 AND ((attempt_count = 0) = (first_dispatch_at IS NULL))),
    CONSTRAINT ck_mail_batch_status CHECK (status IN ('pending', 'dispatching', 'delivered', 'failed', 'canceled', 'uncertain') AND ((status IN ('pending','dispatching')) = (pending_uids IS NOT NULL)) AND (pending_uids IS NULL OR cardinality(pending_uids) = message_count) AND ((status IN ('failed','canceled','uncertain')) = (reason IS NOT NULL)) AND (status NOT IN ('dispatching','delivered','uncertain') OR attempt_count > 0) AND (ready_at IS NULL OR status = 'pending')),
    FOREIGN KEY(account_id) REFERENCES email_accounts (id),
    UNIQUE (originating_occurrence_id),
    FOREIGN KEY(originating_occurrence_id) REFERENCES scheduled_occurrences (id)
    )
    """,
    """
    CREATE UNIQUE INDEX ix_mail_batches_active_task ON mail_notification_batches (task_id) WHERE status IN ('pending','dispatching')
    """,
    """
    CREATE INDEX ix_mail_batches_dispatching_account ON mail_notification_batches (account_id) WHERE status = 'dispatching'
    """,
    """
    ALTER TABLE execution_attempts ADD COLUMN batch_id UUID CONSTRAINT fk_execution_attempts_mail_batch REFERENCES mail_notification_batches(id)
    """,
)

_DOWNGRADE = (
    """
    ALTER TABLE execution_attempts DROP COLUMN batch_id
    """,
    """
    DROP TABLE mail_notification_batches
    """,
    """
    DROP TABLE mailbox_sync_state
    """,
    """
    ALTER TABLE scheduled_occurrences DROP CONSTRAINT ck_scheduled_occurrences_status, DROP CONSTRAINT ck_scheduled_occurrences_reason
    """,
    """
    ALTER TABLE scheduled_occurrences ADD CONSTRAINT ck_scheduled_occurrences_status CHECK (status IN ('ready','claimed','dispatching','retry_wait','delivered','failed','canceled','missed','review_required'))
    """,
    """
    ALTER TABLE scheduled_occurrences ADD CONSTRAINT ck_scheduled_occurrences_reason CHECK ((reason IS NOT NULL) = (status IN ('failed','canceled','missed','review_required')))
    """,
    """
    ALTER TABLE reminder_delivery_grants DROP CONSTRAINT ck_reminder_delivery_grants_scope, DROP COLUMN email_account_id, DROP COLUMN account_generation
    """,
    """
    ALTER TABLE reminder_delivery_grants ADD CONSTRAINT ck_reminder_delivery_grants_scope CHECK (actor_id > 0 AND bot_id > 0 AND chat_id > 0 AND action = 'send_reminder')
    """,
    """
    DROP INDEX ix_tasks_enabled_email_account
    """,
    """
    ALTER TABLE tasks DROP CONSTRAINT ck_tasks_type, DROP COLUMN email_account_id, ALTER COLUMN task_type TYPE VARCHAR(8), ALTER COLUMN reminder_text SET NOT NULL
    """,
    """
    ALTER TABLE tasks ADD CONSTRAINT ck_tasks_type CHECK (task_type = 'reminder'), ADD CONSTRAINT ck_tasks_text CHECK (length(btrim(reminder_text)) > 0)
    """,
    """
    DROP TABLE email_accounts
    """,
)


def upgrade() -> None:
    for statement in _UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    connection = op.get_bind()
    if connection.scalar(
        text(
            "SELECT EXISTS (SELECT 1 FROM email_accounts) OR EXISTS "
            "(SELECT 1 FROM scheduled_occurrences WHERE task_type = 'email_monitor')"
        )
    ):
        raise RuntimeError("Cannot downgrade while email data exists.")
    for statement in _DOWNGRADE:
        op.execute(statement)
