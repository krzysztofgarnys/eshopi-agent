"""Separate scoped capability proposals from reviewed report categories."""

from alembic import op

revision = "0015_semantic_gap_categories"
down_revision = "0014_capability_gap_observations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE capability_gap_categories (
            actor_id bigint NOT NULL, chat_id bigint NOT NULL, bot_id bigint NOT NULL,
            capability_id varchar(64) NOT NULL, state varchar(10) DEFAULT 'pending' NOT NULL,
            canonical_id varchar(64), reviewed_by varchar, reviewed_at timestamptz,
            PRIMARY KEY (actor_id, chat_id, bot_id, capability_id),
            CONSTRAINT ck_gap_review_state CHECK (state IN ('pending', 'approved', 'rejected')),
            CONSTRAINT ck_gap_review_target CHECK ((state = 'approved') = (canonical_id IS NOT NULL))
        )
    """)
    op.execute("""
        ALTER TABLE capability_gap_observations ADD COLUMN candidate_id varchar(64),
        ADD CONSTRAINT ck_gap_review_reference CHECK (
            (candidate_id IS NULL AND capability_id IN ('email.auto_reply', 'allegro.stock_sync'))
            OR (candidate_id IS NOT NULL AND candidate_id = capability_id)
        ) NOT VALID,
        ADD CONSTRAINT fk_gap_candidate FOREIGN KEY (actor_id, chat_id, bot_id, candidate_id)
            REFERENCES capability_gap_categories (actor_id, chat_id, bot_id, capability_id)
    """)
    op.execute("REVOKE ALL ON capability_gap_categories FROM PUBLIC")
    op.execute("""
        DO $$
        DECLARE runtime_role text;
        BEGIN
            FOREACH runtime_role IN ARRAY ARRAY[
                'eshopi_bot', 'eshopi_worker', 'eshopi_credential_operator', 'eshopi_account_lock'
            ] LOOP
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = runtime_role) THEN
                    EXECUTE format('REVOKE ALL ON capability_gap_categories FROM %I', runtime_role);
                END IF;
            END LOOP;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'eshopi_bot') THEN
                GRANT SELECT, INSERT (actor_id, chat_id, bot_id, capability_id)
                    ON capability_gap_categories TO eshopi_bot;
            END IF;
        END $$
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM capability_gap_categories) THEN
                RAISE EXCEPTION 'Semantic category history requires migration 0015';
            END IF;
        END $$
    """)
    op.drop_column("capability_gap_observations", "candidate_id")
    op.drop_table("capability_gap_categories")
