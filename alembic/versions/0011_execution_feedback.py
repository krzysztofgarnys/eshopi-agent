"""Store bounded execution observations and draft ratings."""

from alembic import op

revision = "0011_execution_feedback"
down_revision = "0010_email_recovery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("email_classifications", "email_reply_operations"):
        op.execute(f"""
            ALTER TABLE {table}
            ADD COLUMN model_id varchar(128) CHECK (model_id ~ '^[A-Za-z0-9._:/-]+$'),
            ADD COLUMN model_duration_ms bigint CHECK (model_duration_ms >= 0)
        """)
    op.execute("""
        CREATE TABLE email_draft_feedback (
            draft_id uuid NOT NULL REFERENCES email_reply_drafts(id),
            draft_revision bigint NOT NULL,
            rating varchar(8) NOT NULL,
            reason varchar(16),
            comment varchar(400),
            created_at timestamptz NOT NULL,
            PRIMARY KEY (draft_id, draft_revision),
            CONSTRAINT ck_email_draft_feedback_rating CHECK (
                draft_revision > 0 AND rating IN ('positive', 'negative')
            ),
            CONSTRAINT ck_email_draft_feedback_detail CHECK (
                (reason IS NULL OR (rating = 'negative' AND comment IS NULL
                    AND reason IN ('factual_issue', 'missing_context', 'tone_or_wording')))
                AND (comment IS NULL OR (rating = 'negative'
                    AND length(btrim(comment)) BETWEEN 1 AND 400 AND comment = btrim(comment)))
            )
        )
    """)


def downgrade() -> None:
    op.drop_table("email_draft_feedback")
    for table in ("email_reply_operations", "email_classifications"):
        op.drop_column(table, "model_duration_ms")
        op.drop_column(table, "model_id")
