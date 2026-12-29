"""Store replay-safe observations of named capability gaps."""

from alembic import op

revision = "0014_capability_gap_observations"
down_revision = "0013_prompt_improvement"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE capability_gap_observations (
            actor_id bigint NOT NULL,
            chat_id bigint NOT NULL,
            bot_id bigint NOT NULL,
            request_digest varchar(64) NOT NULL,
            capability_id varchar(64) NOT NULL,
            capability_description varchar(120) NOT NULL,
            recorded_at timestamptz NOT NULL,
            PRIMARY KEY (actor_id, chat_id, bot_id, request_digest),
            CONSTRAINT ck_gap_scope_positive CHECK (actor_id > 0 AND chat_id > 0 AND bot_id > 0),
            CONSTRAINT ck_gap_request_digest CHECK (request_digest ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_gap_capability_id CHECK (capability_id ~ '^[a-z][a-z0-9_]*([.][a-z][a-z0-9_]*)+$'),
            CONSTRAINT ck_gap_description CHECK (char_length(capability_description) > 0)
        )
    """)
    op.execute("REVOKE ALL ON capability_gap_observations FROM PUBLIC")
    op.execute("""
        DO $$
        DECLARE runtime_role text;
        BEGIN
            FOREACH runtime_role IN ARRAY ARRAY[
                'eshopi_bot', 'eshopi_worker', 'eshopi_credential_operator', 'eshopi_account_lock'
            ] LOOP
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = runtime_role) THEN
                    EXECUTE format('REVOKE ALL ON capability_gap_observations FROM %I', runtime_role);
                END IF;
            END LOOP;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'eshopi_bot') THEN
                GRANT SELECT, INSERT ON capability_gap_observations TO eshopi_bot;
            END IF;
        END $$
    """)


def downgrade() -> None:
    op.drop_table("capability_gap_observations")
