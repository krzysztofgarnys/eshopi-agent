"""Record operator prompt improvement requests and their evaluation pair."""

from alembic import op

revision = "0013_prompt_improvement"
down_revision = "0012_prompt_versions_evals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE email_prompt_improvements (
            id uuid PRIMARY KEY,
            actor text NOT NULL,
            capability varchar(14) NOT NULL CHECK (capability IN ('classification', 'reply')),
            operation text NOT NULL DEFAULT 'improve' CHECK (operation = 'improve'),
            started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            finished_at timestamptz,
            baseline_id bigint REFERENCES email_prompt_versions(id),
            activation_id bigint REFERENCES email_prompt_activations(id),
            candidate_id bigint UNIQUE REFERENCES email_prompt_versions(id),
            baseline_run_id uuid UNIQUE REFERENCES email_prompt_evaluation_runs(id),
            candidate_run_id uuid UNIQUE REFERENCES email_prompt_evaluation_runs(id),
            stage text NOT NULL CHECK (stage IN ('requested', 'captured', 'registered',
                'baseline_run', 'candidate_run', 'finished')),
            outcome text CHECK (outcome IN ('insufficient_evidence', 'proposal_rejected',
                'consider_activation', 'no_improvement', 'keep_baseline', 'inconclusive', 'failed')),
            reason text CHECK (reason IN ('provider_denied', 'invalid_configuration',
                'proposal_rejected', 'evidence_changed', 'comparison_unavailable',
                'stale_baseline', 'timeout', 'interrupted', 'operation_failed')),
            CHECK ((stage = 'finished') = (finished_at IS NOT NULL)),
            CHECK ((finished_at IS NULL) = (outcome IS NULL)),
            CHECK ((baseline_id IS NULL) = (activation_id IS NULL)),
            CHECK (candidate_id IS NULL OR baseline_id IS NOT NULL),
            CHECK (baseline_run_id IS NULL OR candidate_id IS NOT NULL),
            CHECK (candidate_run_id IS NULL OR baseline_run_id IS NOT NULL)
        )
    """)
    op.execute("REVOKE ALL ON email_prompt_improvements FROM PUBLIC")
    op.execute("""
        DO $$
        DECLARE runtime_role text;
        BEGIN
            FOREACH runtime_role IN ARRAY ARRAY[
                'eshopi_bot', 'eshopi_worker', 'eshopi_credential_operator', 'eshopi_account_lock'
            ] LOOP
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = runtime_role) THEN
                    EXECUTE format('REVOKE ALL ON email_prompt_improvements FROM %I', runtime_role);
                END IF;
            END LOOP;
        END $$
    """)


def downgrade() -> None:
    op.drop_table("email_prompt_improvements")
