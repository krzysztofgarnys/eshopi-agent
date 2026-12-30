"""Add scoped workflow definitions, pinned revisions and execution history."""

from alembic import op

revision = "0016_workflow_engine"
down_revision = "0015_semantic_gap_categories"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_tasks_type", "tasks", type_="check")
    op.create_check_constraint(
        "ck_tasks_type",
        "tasks",
        "(task_type = 'reminder' AND email_account_id IS NULL AND reminder_text IS NOT NULL AND length(btrim(reminder_text)) > 0) OR (task_type = 'email_monitor' AND email_account_id IS NOT NULL AND reminder_text IS NULL) OR (task_type = 'workflow' AND email_account_id IS NULL AND reminder_text IS NULL)",
    )
    op.drop_constraint(
        "ck_reminder_delivery_grants_scope", "reminder_delivery_grants", type_="check"
    )
    op.create_check_constraint(
        "ck_reminder_delivery_grants_scope",
        "reminder_delivery_grants",
        "actor_id > 0 AND bot_id > 0 AND chat_id > 0 AND ((action IN ('send_reminder', 'run_workflow') AND email_account_id IS NULL AND account_generation IS NULL) OR (action IN ('email_read_notify', 'email_classify_notify') AND email_account_id IS NOT NULL AND account_generation IS NOT NULL AND account_generation > 0))",
    )
    op.execute("""
        CREATE TABLE workflow_definitions (
            id UUID NOT NULL,
            actor_id BIGINT NOT NULL,
            chat_id BIGINT NOT NULL,
            bot_id BIGINT NOT NULL,
            slug VARCHAR(64) NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT uq_workflow_definition_slug UNIQUE (actor_id, chat_id, bot_id, slug),
            CONSTRAINT uq_workflow_definition_scope UNIQUE (id, actor_id, chat_id, bot_id),
            CONSTRAINT ck_workflow_definition_scope CHECK (actor_id > 0 AND chat_id > 0 AND bot_id > 0),
            CONSTRAINT ck_workflow_definition_slug CHECK (slug ~ '^[a-z][a-z0-9-]*$')
        )
    """)
    op.execute("""
        CREATE TABLE workflow_definition_revisions (
            id UUID NOT NULL,
            definition_id UUID NOT NULL,
            revision INTEGER NOT NULL,
            format_version INTEGER NOT NULL,
            definition JSONB NOT NULL,
            digest VARCHAR(64) NOT NULL,
            imported_at TIMESTAMP WITH TIME ZONE NOT NULL,
            PRIMARY KEY (id),
            CONSTRAINT uq_workflow_revision_number UNIQUE (definition_id, revision),
            CONSTRAINT uq_workflow_revision_definition UNIQUE (definition_id, id),
            CONSTRAINT ck_workflow_revision_versions CHECK (revision > 0 AND format_version > 0),
            CONSTRAINT ck_workflow_revision_digest CHECK (digest ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_workflow_revision_steps CHECK (CASE WHEN jsonb_typeof(definition) = 'object' AND jsonb_typeof(definition->'steps') = 'array' THEN jsonb_array_length(definition->'steps') BETWEEN 1 AND 32 ELSE FALSE END),
            FOREIGN KEY(definition_id) REFERENCES workflow_definitions (id)
        )
    """)
    op.execute("""
        CREATE TABLE workflow_runs (
            id UUID NOT NULL,
            actor_id BIGINT NOT NULL,
            chat_id BIGINT NOT NULL,
            bot_id BIGINT NOT NULL,
            definition_id UUID NOT NULL,
            revision_id UUID NOT NULL,
            trigger_kind VARCHAR(9) NOT NULL,
            manual_delivery_key VARCHAR(71),
            occurrence_id UUID,
            schedule_task_id UUID,
            grant_id UUID,
            approved_actions JSONB NOT NULL,
            status VARCHAR(16) NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            started_at TIMESTAMP WITH TIME ZONE,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
            finished_at TIMESTAMP WITH TIME ZONE,
            safe_reason VARCHAR(40),
            PRIMARY KEY (id),
            CONSTRAINT fk_workflow_run_scope FOREIGN KEY(definition_id, actor_id, chat_id, bot_id) REFERENCES workflow_definitions (id, actor_id, chat_id, bot_id),
            CONSTRAINT fk_workflow_run_revision FOREIGN KEY(definition_id, revision_id) REFERENCES workflow_definition_revisions (definition_id, id),
            CONSTRAINT uq_workflow_run_manual UNIQUE (actor_id, chat_id, bot_id, manual_delivery_key),
            CONSTRAINT uq_workflow_run_occurrence UNIQUE (occurrence_id),
            CONSTRAINT ck_workflow_run_trigger CHECK ((trigger_kind = 'manual' AND manual_delivery_key IS NOT NULL AND occurrence_id IS NULL AND schedule_task_id IS NULL AND grant_id IS NULL) OR (trigger_kind = 'scheduled' AND manual_delivery_key IS NULL AND occurrence_id IS NOT NULL AND schedule_task_id IS NOT NULL AND grant_id IS NOT NULL)),
            CONSTRAINT ck_workflow_run_approval CHECK (jsonb_typeof(approved_actions) = 'array'),
            CONSTRAINT ck_workflow_run_status CHECK (status IN ('queued', 'running', 'waiting_retry', 'reconciling', 'succeeded', 'blocked', 'failed', 'review_required')),
            CONSTRAINT ck_workflow_run_lifecycle CHECK ((finished_at IS NOT NULL) = (status IN ('succeeded', 'blocked', 'failed', 'review_required')) AND (safe_reason IS NOT NULL) = (status IN ('blocked', 'failed', 'review_required')) AND (status NOT IN ('running', 'waiting_retry', 'reconciling', 'succeeded') OR started_at IS NOT NULL)),
            CONSTRAINT ck_workflow_run_times CHECK (updated_at >= created_at AND started_at >= created_at IS NOT FALSE AND finished_at >= coalesce(started_at, created_at) IS NOT FALSE AND updated_at >= started_at IS NOT FALSE AND updated_at >= finished_at IS NOT FALSE),
            FOREIGN KEY(manual_delivery_key) REFERENCES mutation_receipts (delivery_key),
            FOREIGN KEY(occurrence_id) REFERENCES scheduled_occurrences (id)
        )
    """)
    op.execute(
        "CREATE UNIQUE INDEX ix_workflow_run_active_schedule ON workflow_runs (schedule_task_id) WHERE schedule_task_id IS NOT NULL AND status IN ('queued', 'running', 'waiting_retry', 'reconciling')"
    )
    op.execute("""
        CREATE TABLE workflow_schedule_bindings (
            task_id UUID NOT NULL,
            definition_id UUID NOT NULL,
            revision_id UUID NOT NULL,
            grant_id UUID,
            approved_actions JSONB NOT NULL,
            PRIMARY KEY (task_id),
            CONSTRAINT uq_workflow_schedule_definition UNIQUE (definition_id),
            CONSTRAINT fk_workflow_schedule_revision FOREIGN KEY(definition_id, revision_id) REFERENCES workflow_definition_revisions (definition_id, id),
            CONSTRAINT ck_workflow_schedule_approval CHECK (jsonb_typeof(approved_actions) = 'array' AND (grant_id IS NOT NULL OR approved_actions = '[]'::jsonb)),
            FOREIGN KEY(task_id) REFERENCES tasks (id)
        )
    """)
    op.execute("""
        CREATE TABLE workflow_step_runs (
            run_id UUID NOT NULL,
            position INTEGER NOT NULL,
            step_id VARCHAR(64) NOT NULL,
            skill_id VARCHAR(96) NOT NULL,
            contract_version INTEGER NOT NULL,
            status VARCHAR(16) NOT NULL,
            ready_at TIMESTAMP WITH TIME ZONE,
            claim_token UUID,
            claim_until TIMESTAMP WITH TIME ZONE,
            reconcile_until TIMESTAMP WITH TIME ZONE,
            attempt_count INTEGER NOT NULL,
            output JSONB,
            safe_reason VARCHAR(40),
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            started_at TIMESTAMP WITH TIME ZONE,
            updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
            finished_at TIMESTAMP WITH TIME ZONE,
            PRIMARY KEY (run_id, position),
            CONSTRAINT uq_workflow_step_identity UNIQUE (run_id, step_id),
            CONSTRAINT ck_workflow_step_counters CHECK (position BETWEEN 1 AND 32 AND contract_version > 0 AND attempt_count >= 0),
            CONSTRAINT ck_workflow_step_identifiers CHECK (step_id ~ '^[a-z][a-z0-9-]*$' AND skill_id ~ '^[a-z][a-z0-9_]*([.][a-z][a-z0-9_]*)+$'),
            CONSTRAINT ck_workflow_step_status CHECK (status IN ('pending', 'ready', 'retry_wait', 'claimed', 'dispatching', 'reconciling', 'succeeded', 'blocked', 'failed', 'review_required', 'skipped')),
            CONSTRAINT ck_workflow_step_lifecycle CHECK ((ready_at IS NOT NULL) = (status IN ('ready', 'retry_wait')) AND (claim_token IS NOT NULL) = (status IN ('claimed', 'dispatching', 'reconciling')) AND (claim_until IS NOT NULL) = (claim_token IS NOT NULL) AND (reconcile_until IS NOT NULL) = (status = 'reconciling') AND (finished_at IS NOT NULL) = (status IN ('succeeded', 'blocked', 'failed', 'review_required', 'skipped')) AND (output IS NOT NULL) = (status = 'succeeded') AND (safe_reason IS NOT NULL) = (status IN ('blocked', 'failed', 'review_required', 'skipped')) AND (status NOT IN ('claimed', 'dispatching', 'reconciling', 'retry_wait', 'succeeded') OR started_at IS NOT NULL)),
            CONSTRAINT ck_workflow_step_times CHECK (updated_at >= created_at AND started_at >= created_at IS NOT FALSE AND finished_at >= coalesce(started_at, created_at) IS NOT FALSE AND updated_at >= started_at IS NOT FALSE AND updated_at >= finished_at IS NOT FALSE),
            FOREIGN KEY(run_id) REFERENCES workflow_runs (id)
        )
    """)
    op.execute(
        "CREATE UNIQUE INDEX ix_workflow_step_active ON workflow_step_runs (run_id) WHERE status IN ('ready', 'retry_wait', 'claimed', 'dispatching', 'reconciling')"
    )
    op.execute("""
        CREATE TABLE workflow_step_attempts (
            run_id UUID NOT NULL,
            position INTEGER NOT NULL,
            number INTEGER NOT NULL,
            claim_token UUID NOT NULL,
            started_at TIMESTAMP WITH TIME ZONE NOT NULL,
            intent_at TIMESTAMP WITH TIME ZONE,
            finished_at TIMESTAMP WITH TIME ZONE,
            outcome VARCHAR(20) NOT NULL,
            provider_reference VARCHAR(128),
            PRIMARY KEY (run_id, position, number),
            CONSTRAINT fk_workflow_attempt_step FOREIGN KEY(run_id, position) REFERENCES workflow_step_runs (run_id, position),
            CONSTRAINT ck_workflow_attempt_number CHECK (number > 0),
            CONSTRAINT ck_workflow_attempt_outcome CHECK (outcome IN ('in_progress','succeeded','temporary_failure','permanent_failure','blocked','abandoned','uncertain')),
            CONSTRAINT ck_workflow_attempt_lifecycle CHECK ((finished_at IS NULL) = (outcome = 'in_progress') AND (outcome <> 'abandoned' OR intent_at IS NULL) AND (outcome <> 'uncertain' OR intent_at IS NOT NULL) AND (provider_reference IS NULL OR (intent_at IS NOT NULL AND outcome IN ('succeeded','permanent_failure')))),
            CONSTRAINT ck_workflow_attempt_times CHECK (finished_at >= started_at IS NOT FALSE AND intent_at >= started_at IS NOT FALSE AND intent_at <= finished_at IS NOT FALSE)
        )
    """)
    op.execute(
        "CREATE UNIQUE INDEX ix_workflow_attempt_open ON workflow_step_attempts (run_id, position) WHERE outcome = 'in_progress'"
    )
    op.execute(
        "REVOKE ALL ON workflow_definitions, workflow_definition_revisions, workflow_schedule_bindings, workflow_runs, workflow_step_runs, workflow_step_attempts FROM PUBLIC"
    )
    op.execute("""
        DO $$ DECLARE runtime_role text;
        BEGIN
            FOREACH runtime_role IN ARRAY ARRAY[
                'eshopi_bot', 'eshopi_worker', 'eshopi_credential_operator', 'eshopi_account_lock'
            ] LOOP
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = runtime_role) THEN
                    EXECUTE format('REVOKE ALL ON workflow_definitions, workflow_definition_revisions, workflow_schedule_bindings, workflow_runs, workflow_step_runs, workflow_step_attempts FROM %I', runtime_role);
                END IF;
            END LOOP;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'eshopi_bot') THEN
                GRANT SELECT ON
                    workflow_definitions, workflow_definition_revisions, workflow_schedule_bindings,
                    workflow_runs TO eshopi_bot;
                GRANT SELECT (run_id, position, step_id, skill_id, contract_version, status,
                    attempt_count, safe_reason, created_at, started_at, updated_at, finished_at)
                    ON workflow_step_runs TO eshopi_bot;
                GRANT SELECT (run_id, position, number, started_at, finished_at, outcome)
                    ON workflow_step_attempts TO eshopi_bot;
                GRANT INSERT ON workflow_schedule_bindings, workflow_step_runs TO eshopi_bot;
                GRANT INSERT (id, actor_id, chat_id, bot_id, definition_id, revision_id, trigger_kind,
                    manual_delivery_key, approved_actions, status, created_at, updated_at) ON workflow_runs TO eshopi_bot;
                GRANT UPDATE (revision_id, grant_id, approved_actions) ON workflow_schedule_bindings TO eshopi_bot;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'eshopi_worker') THEN
                GRANT SELECT ON workflow_definitions, workflow_definition_revisions,
                    workflow_schedule_bindings, workflow_runs, workflow_step_runs, workflow_step_attempts TO eshopi_worker;
                GRANT INSERT ON workflow_step_runs, workflow_step_attempts TO eshopi_worker;
                GRANT INSERT (id, actor_id, chat_id, bot_id, definition_id, revision_id, trigger_kind,
                    occurrence_id, schedule_task_id, grant_id, approved_actions, status, created_at, updated_at)
                    ON workflow_runs TO eshopi_worker;
                GRANT UPDATE (status, started_at, updated_at, finished_at, safe_reason) ON workflow_runs TO eshopi_worker;
                GRANT UPDATE (status, ready_at, claim_token, claim_until, reconcile_until, attempt_count,
                    output, safe_reason, started_at, updated_at, finished_at) ON workflow_step_runs TO eshopi_worker;
                GRANT UPDATE (intent_at, finished_at, outcome, provider_reference) ON workflow_step_attempts TO eshopi_worker;
            END IF;
        END $$;
    """)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM workflow_definitions)
                OR EXISTS (SELECT 1 FROM tasks WHERE task_type = 'workflow')
                OR EXISTS (SELECT 1 FROM reminder_delivery_grants WHERE action = 'run_workflow') THEN
                RAISE EXCEPTION 'Workflow history requires migration 0016';
            END IF;
        END $$;
    """)
    op.drop_table("workflow_step_attempts")
    op.drop_table("workflow_step_runs")
    op.drop_table("workflow_runs")
    op.drop_table("workflow_schedule_bindings")
    op.drop_table("workflow_definition_revisions")
    op.drop_table("workflow_definitions")
    op.drop_constraint(
        "ck_reminder_delivery_grants_scope", "reminder_delivery_grants", type_="check"
    )
    op.create_check_constraint(
        "ck_reminder_delivery_grants_scope",
        "reminder_delivery_grants",
        "actor_id > 0 AND bot_id > 0 AND chat_id > 0 AND "
        "((action = 'send_reminder' AND email_account_id IS NULL AND account_generation IS NULL) OR "
        "(action IN ('email_read_notify', 'email_classify_notify') AND email_account_id IS NOT NULL "
        "AND account_generation IS NOT NULL AND account_generation > 0))",
    )
    op.drop_constraint("ck_tasks_type", "tasks", type_="check")
    op.create_check_constraint(
        "ck_tasks_type",
        "tasks",
        "(task_type = 'reminder' AND email_account_id IS NULL "
        "AND reminder_text IS NOT NULL AND length(btrim(reminder_text)) > 0) OR "
        "(task_type = 'email_monitor' AND email_account_id IS NOT NULL AND reminder_text IS NULL)",
    )
