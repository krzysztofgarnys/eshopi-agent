"""Persist conversational reply selections and result delivery."""

from alembic import op

revision = "0009_conversational_replies"
down_revision = "0008_ai_email_reply"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE email_reply_operations ADD COLUMN result_draft_revision bigint CHECK (result_draft_revision > 0)"
    )
    op.execute(
        "ALTER TABLE email_reply_draft_payloads ADD COLUMN courtesy_spans bigint[]"
    )
    op.execute("""
        CREATE TABLE conversation_contexts (
        actor_id BIGINT NOT NULL,
        chat_id BIGINT NOT NULL,
        bot_id BIGINT NOT NULL,
        focus JSONB,
        clarification VARCHAR(12),
        locale VARCHAR(2) NOT NULL,
        revision BIGINT NOT NULL,
        update_id BIGINT NOT NULL,
        expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
        PRIMARY KEY (actor_id, chat_id, bot_id),
        CONSTRAINT ck_conversation_context_scope CHECK (actor_id > 0 AND chat_id > 0 AND bot_id > 0),
        CONSTRAINT ck_conversation_context_state CHECK (locale IN ('en','pl') AND revision > 0)
        )
    """)
    op.execute("""
        CREATE INDEX ix_conversation_context_expiry ON conversation_contexts (expires_at)
    """)
    op.execute("""
        CREATE TABLE conversation_views (
        id UUID NOT NULL,
        message_id BIGINT,
        "references" JSONB NOT NULL,
        actions JSONB NOT NULL,
        locale VARCHAR(2) NOT NULL,
        expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
        actor_id BIGINT NOT NULL,
        chat_id BIGINT NOT NULL,
        bot_id BIGINT NOT NULL,
        PRIMARY KEY (id),
        CONSTRAINT ck_conversation_view_scope CHECK (actor_id > 0 AND chat_id > 0 AND bot_id > 0),
        CONSTRAINT ck_conversation_view_message CHECK (message_id IS NULL OR message_id > 0),
        CONSTRAINT ck_conversation_view_references CHECK (jsonb_typeof("references") = 'array' AND jsonb_array_length("references") <= 10),
        CONSTRAINT ck_conversation_view_actions CHECK (jsonb_typeof(actions) = 'array' AND jsonb_array_length(actions) <= 14),
        CONSTRAINT uq_conversation_view_message UNIQUE (actor_id, chat_id, bot_id, message_id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_conversation_view_expiry ON conversation_views (expires_at)
    """)
    op.execute("""
        CREATE TABLE result_notifications (
        id UUID NOT NULL,
        source_kind VARCHAR(16) NOT NULL,
        source_id UUID NOT NULL,
        locale VARCHAR(2) NOT NULL,
        state VARCHAR(12) NOT NULL,
        claim_token UUID,
        lease_until TIMESTAMP WITH TIME ZONE,
        dispatch_at TIMESTAMP WITH TIME ZONE,
        view_id UUID,
        safe_reason VARCHAR(40),
        created_at TIMESTAMP WITH TIME ZONE NOT NULL,
        settled_at TIMESTAMP WITH TIME ZONE,
        actor_id BIGINT NOT NULL,
        chat_id BIGINT NOT NULL,
        bot_id BIGINT NOT NULL,
        PRIMARY KEY (id),
        CONSTRAINT ck_result_notification_scope CHECK (actor_id > 0 AND chat_id > 0 AND bot_id > 0),
        CONSTRAINT ck_result_notification_source CHECK (source_kind IN ('reply_operation','reply_delivery') AND locale IN ('en','pl')),
        CONSTRAINT ck_result_notification_state CHECK (state IN ('pending','claimed','dispatching','delivered','failed','uncertain')),
        CONSTRAINT ck_result_notification_claim CHECK ((claim_token IS NULL) = (lease_until IS NULL) AND (claim_token IS NOT NULL) = (state IN ('claimed','dispatching'))),
        CONSTRAINT uq_result_notification_source UNIQUE (source_kind, source_id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_result_notification_work ON result_notifications (actor_id, bot_id, created_at) WHERE state IN ('pending','claimed','dispatching')
    """)


def downgrade() -> None:
    op.drop_table("result_notifications")
    op.drop_table("conversation_views")
    op.drop_table("conversation_contexts")
    op.drop_column("email_reply_draft_payloads", "courtesy_spans")
    op.drop_column("email_reply_operations", "result_draft_revision")
