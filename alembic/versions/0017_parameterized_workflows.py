"""Preserve 017 evidence and install the parameterized workflow persistence foundation."""

from alembic import op

revision = "0017_parameterized_workflows"
down_revision = "0016_workflow_engine"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    schema = connection.exec_driver_sql("SELECT current_schema()").scalar_one()
    namespace = connection.dialect.identifier_preparer.quote_schema(schema)
    connection.exec_driver_sql("""
        CREATE TABLE workflow_schedule_approvals (
            generation_id UUID NOT NULL,
            task_id UUID NOT NULL,
            definition_id UUID NOT NULL,
            revision_id UUID NOT NULL,
            delivery_key VARCHAR(71),
            actor_id BIGINT NOT NULL,
            chat_id BIGINT NOT NULL,
            bot_id BIGINT NOT NULL,
            effective_parameters JSONB NOT NULL,
            approved_actions JSONB NOT NULL,
            approved_targets JSONB NOT NULL,
            legacy_backfill BOOLEAN NOT NULL,
            cadence JSONB NOT NULL,
            timezone VARCHAR(128),
            approved_purposes JSONB NOT NULL,
            PRIMARY KEY (generation_id),
            CONSTRAINT uq_approval_task_generation UNIQUE (task_id, generation_id),
            CONSTRAINT uq_approval_binding UNIQUE (task_id, generation_id, definition_id, revision_id),
            CONSTRAINT uq_approval_delivery UNIQUE (delivery_key),
            FOREIGN KEY(definition_id, revision_id) REFERENCES workflow_definition_revisions (definition_id, id),
            CONSTRAINT ck_approval_scope CHECK (actor_id > 0 AND chat_id > 0 AND bot_id > 0),
            CONSTRAINT ck_approval_snapshot CHECK (legacy_backfill = (delivery_key IS NULL) AND jsonb_typeof(effective_parameters)='object' AND jsonb_typeof(approved_targets)='object' AND jsonb_typeof(approved_actions)='array' AND jsonb_typeof(approved_purposes)='array'),
            CONSTRAINT ck_approval_cadence CHECK (jsonb_typeof(cadence)='object' AND cadence ? 'frequency' AND ((cadence->>'frequency'='interval' AND timezone IS NULL) OR (cadence->>'frequency' IN ('daily','weekly') AND timezone IS NOT NULL AND length(timezone)>0)) IS TRUE),
            FOREIGN KEY(delivery_key) REFERENCES mutation_receipts (delivery_key)
        );


        CREATE TABLE email_mailbox_grants (
            id UUID NOT NULL,
            actor_id BIGINT NOT NULL,
            chat_id BIGINT NOT NULL,
            bot_id BIGINT NOT NULL,
            account_id UUID NOT NULL,
            account_generation BIGINT NOT NULL,
            folder VARCHAR(5) NOT NULL,
            action VARCHAR(24) NOT NULL,
            activated_at TIMESTAMP WITH TIME ZONE NOT NULL,
            revoked_at TIMESTAMP WITH TIME ZONE,
            PRIMARY KEY (id),
            CONSTRAINT ck_mail_grant_scope CHECK (actor_id > 0 AND chat_id > 0 AND bot_id > 0),
            CONSTRAINT ck_mail_grant_authority CHECK (folder='INBOX' AND account_generation>0 AND action IN ('read','classify','attention_summary') AND revoked_at>=activated_at),
            FOREIGN KEY(account_id) REFERENCES email_accounts (id)
        );
        CREATE UNIQUE INDEX uq_mail_grant_live ON email_mailbox_grants (actor_id, chat_id, bot_id, account_id, account_generation, folder, action) WHERE revoked_at IS NULL;

        CREATE TABLE mailbox_folder_sync (
            account_id UUID NOT NULL,
            folder VARCHAR(5) NOT NULL,
            uidvalidity BIGINT,
            scanned_through BIGINT NOT NULL,
            revision BIGINT NOT NULL,
            observed_uidvalidity BIGINT,
            reset_uidvalidity BIGINT,
            continuity_state VARCHAR(16) NOT NULL,
            continuity_reason VARCHAR(48),
            writer_type VARCHAR(10),
            writer_id UUID,
            authorization_generation BIGINT,
            writer_epoch BIGINT NOT NULL,
            scan_claim_token UUID,
            scan_deadline TIMESTAMP WITH TIME ZONE,
            PRIMARY KEY (account_id, folder),
            CONSTRAINT ck_folder_cursor CHECK (folder='INBOX' AND uidvalidity BETWEEN 1 AND 4294967295 AND scanned_through BETWEEN 0 AND 4294967295 AND (uidvalidity IS NOT NULL OR scanned_through=0) AND revision>=0 AND writer_epoch>=0 AND observed_uidvalidity BETWEEN 1 AND 4294967295 AND (reset_uidvalidity IS NULL OR (observed_uidvalidity IS NOT NULL AND observed_uidvalidity=reset_uidvalidity))),
            CONSTRAINT ck_folder_continuity CHECK (continuity_state IN ('new','verified','held') AND (continuity_state<>'held' OR (continuity_reason IS NOT NULL AND length(continuity_reason)>0)) AND (continuity_state<>'verified' OR uidvalidity IS NOT NULL)),
            CONSTRAINT ck_folder_writer CHECK (num_nonnulls(writer_type,writer_id,authorization_generation) IN (0,3) AND writer_type IN ('monitor','schedule','manual') AND authorization_generation>0 AND (scan_claim_token IS NULL)=(scan_deadline IS NULL) AND (scan_claim_token IS NULL OR writer_id IS NOT NULL)),
            FOREIGN KEY(account_id) REFERENCES email_accounts (id)
        );


        CREATE TABLE email_message_sources (
            id UUID NOT NULL,
            account_id UUID NOT NULL,
            folder VARCHAR(5) NOT NULL,
            uidvalidity BIGINT NOT NULL,
            uid BIGINT NOT NULL,
            received_at TIMESTAMP WITH TIME ZONE,
            discovered_at TIMESTAMP WITH TIME ZONE NOT NULL,
            case_state VARCHAR(12) DEFAULT 'open' NOT NULL,
            case_revision BIGINT DEFAULT 0 NOT NULL,
            disposition VARCHAR(24) NOT NULL,
            parent_source_id UUID,
            PRIMARY KEY (id),
            FOREIGN KEY(account_id, folder) REFERENCES mailbox_folder_sync (account_id, folder),
            CONSTRAINT uq_source_identity UNIQUE (account_id, folder, uidvalidity, uid),
            CONSTRAINT uq_source_folder UNIQUE (id, account_id, folder),
            CONSTRAINT uq_source_uid UNIQUE (id, account_id, uidvalidity, uid),
            FOREIGN KEY(parent_source_id, account_id, folder) REFERENCES email_message_sources (id, account_id, folder),
            CONSTRAINT ck_source_identity CHECK (uidvalidity BETWEEN 1 AND 4294967295 AND uid BETWEEN 1 AND 4294967295 AND case_state IN ('open','resolved') AND case_revision>=0 AND parent_source_id<>id AND disposition IN ('pending','deferred','classified','held','unavailable','expired','handled','discovered','unclassified'))
        );
        CREATE INDEX ix_source_selection ON email_message_sources (account_id, folder, received_at, uidvalidity, uid) WHERE case_state='open';

        CREATE TABLE email_coverage_intervals (
            id UUID NOT NULL,
            account_id UUID NOT NULL,
            folder VARCHAR(5) NOT NULL,
            uidvalidity BIGINT,
            period_start TIMESTAMP WITH TIME ZONE,
            period_end TIMESTAMP WITH TIME ZONE NOT NULL,
            scan_evidence VARCHAR(48) NOT NULL,
            coverage_state VARCHAR(12) NOT NULL,
            reason VARCHAR(48),
            PRIMARY KEY (id),
            FOREIGN KEY(account_id, folder) REFERENCES mailbox_folder_sync (account_id, folder),
            CONSTRAINT ck_coverage_interval CHECK (uidvalidity BETWEEN 1 AND 4294967295 AND ((period_start IS NULL AND coverage_state='unknown') OR (period_start IS NOT NULL AND isfinite(period_start) AND period_start<period_end)) AND isfinite(period_end) AND length(scan_evidence)>0 AND (coverage_state='complete' OR (coverage_state='unknown' AND reason IS NOT NULL AND length(reason)>0)))
        );
        CREATE INDEX ix_coverage_period ON email_coverage_intervals (account_id, folder, period_start, period_end);

        CREATE TABLE email_processing_batches (
            id UUID NOT NULL,
            run_id UUID NOT NULL,
            producing_step INTEGER NOT NULL,
            account_id UUID NOT NULL,
            folder VARCHAR(5) NOT NULL,
            actor_id BIGINT NOT NULL,
            chat_id BIGINT NOT NULL,
            bot_id BIGINT NOT NULL,
            grant_generation UUID NOT NULL,
            purpose VARCHAR(24) NOT NULL,
            stage VARCHAR(20) NOT NULL,
            selected_at TIMESTAMP WITH TIME ZONE NOT NULL,
            selection_limit INTEGER NOT NULL,
            PRIMARY KEY (id),
            FOREIGN KEY(account_id, folder) REFERENCES mailbox_folder_sync (account_id, folder),
            CONSTRAINT ck_batch_scope CHECK (actor_id > 0 AND chat_id > 0 AND bot_id > 0),
            CONSTRAINT uq_batch_producer UNIQUE (run_id, producing_step),
            CONSTRAINT uq_batch_purpose UNIQUE (id, purpose),
            FOREIGN KEY(run_id, producing_step) REFERENCES workflow_step_runs (run_id, position),
            CONSTRAINT ck_processing_selection CHECK (selection_limit BETWEEN 1 AND 100 AND ((purpose='classification' AND stage IN ('fetched','classified')) OR (purpose='drafting' AND selection_limit<=50 AND stage IN ('candidates','prepared')) OR (purpose='overdue' AND stage='overdue'))),
            FOREIGN KEY(grant_generation) REFERENCES email_mailbox_grants (id)
        );


        CREATE TABLE email_processing_items (
            batch_id UUID NOT NULL,
            source_id UUID NOT NULL,
            ordinal INTEGER NOT NULL,
            disposition VARCHAR(24) NOT NULL,
            ready_at TIMESTAMP WITH TIME ZONE,
            claim_token UUID,
            lease_until TIMESTAMP WITH TIME ZONE,
            purpose VARCHAR(24) NOT NULL,
            threshold_key INTEGER NOT NULL,
            stage_evidence JSONB NOT NULL,
            PRIMARY KEY (batch_id, source_id),
            FOREIGN KEY(batch_id, purpose) REFERENCES email_processing_batches (id, purpose),
            CONSTRAINT uq_item_ordinal UNIQUE (batch_id, ordinal),
            CONSTRAINT ck_item_evidence CHECK (ordinal BETWEEN 1 AND 100 AND (claim_token IS NULL)=(lease_until IS NULL) AND ((purpose='overdue' AND threshold_key BETWEEN 1 AND 8760) OR (purpose<>'overdue' AND threshold_key=0)) AND jsonb_typeof(stage_evidence)='object' AND octet_length(stage_evidence::text)<=4096 AND disposition IN ('pending','claimed','deferred','completed','skipped','held','failed','unavailable','expired','uncertain')),
            FOREIGN KEY(source_id) REFERENCES email_message_sources (id)
        );
        CREATE INDEX ix_item_due ON email_processing_items (ready_at, batch_id) WHERE ready_at IS NOT NULL;
        CREATE UNIQUE INDEX uq_item_claim ON email_processing_items (source_id, purpose, threshold_key) WHERE claim_token IS NOT NULL;

        CREATE TABLE email_case_events (
            source_id UUID NOT NULL,
            revision BIGINT NOT NULL,
            previous_state VARCHAR(12) NOT NULL,
            state VARCHAR(12) NOT NULL,
            actor_id BIGINT NOT NULL,
            chat_id BIGINT NOT NULL,
            bot_id BIGINT NOT NULL,
            changed_at TIMESTAMP WITH TIME ZONE NOT NULL,
            delivery_key VARCHAR(71) NOT NULL,
            PRIMARY KEY (source_id, revision),
            CONSTRAINT ck_case_scope CHECK (actor_id > 0 AND chat_id > 0 AND bot_id > 0),
            CONSTRAINT uq_case_receipt UNIQUE (delivery_key),
            CONSTRAINT ck_case_transition CHECK (revision>0 AND previous_state IN ('open','resolved') AND state IN ('open','resolved') AND previous_state<>state),
            FOREIGN KEY(source_id) REFERENCES email_message_sources (id),
            FOREIGN KEY(delivery_key) REFERENCES mutation_receipts (delivery_key)
        );


        CREATE TABLE ai_allowance_policies (
            actor_id BIGINT NOT NULL,
            chat_id BIGINT NOT NULL,
            bot_id BIGINT NOT NULL,
            purpose VARCHAR(24) NOT NULL,
            daily_limit INTEGER NOT NULL,
            revision BIGINT NOT NULL,
            changed_at TIMESTAMP WITH TIME ZONE NOT NULL,
            PRIMARY KEY (actor_id, chat_id, bot_id, purpose),
            CONSTRAINT ck_policy_scope CHECK (actor_id > 0 AND chat_id > 0 AND bot_id > 0),
            CONSTRAINT ck_policy_bounds CHECK (daily_limit>=0 AND revision>0 AND purpose IN ('classification','automated_drafting'))
        );


        CREATE TABLE ai_allowance_policy_changes (
            actor_id BIGINT NOT NULL,
            chat_id BIGINT NOT NULL,
            bot_id BIGINT NOT NULL,
            purpose VARCHAR(24) NOT NULL,
            revision BIGINT NOT NULL,
            daily_limit INTEGER NOT NULL,
            changed_at TIMESTAMP WITH TIME ZONE NOT NULL,
            PRIMARY KEY (actor_id, chat_id, bot_id, purpose, revision),
            CONSTRAINT ck_policy_change_bounds CHECK (daily_limit>=0 AND revision>0 AND purpose IN ('classification','automated_drafting')),
            FOREIGN KEY(actor_id, chat_id, bot_id, purpose) REFERENCES ai_allowance_policies (actor_id, chat_id, bot_id, purpose)
        );


        CREATE TABLE ai_allowance_days (
            id UUID NOT NULL,
            actor_id BIGINT NOT NULL,
            chat_id BIGINT NOT NULL,
            bot_id BIGINT NOT NULL,
            purpose VARCHAR(24) NOT NULL,
            utc_date DATE NOT NULL,
            first_exhausted_at TIMESTAMP WITH TIME ZONE,
            exhausted_limit INTEGER,
            PRIMARY KEY (id),
            CONSTRAINT ck_day_scope CHECK (actor_id > 0 AND chat_id > 0 AND bot_id > 0),
            CONSTRAINT uq_allowance_day UNIQUE (actor_id, chat_id, bot_id, purpose, utc_date),
            CONSTRAINT uq_day_purpose UNIQUE (id, purpose),
            CONSTRAINT ck_day_exhaustion CHECK (purpose IN ('classification','automated_drafting') AND (first_exhausted_at IS NULL)=(exhausted_limit IS NULL) AND exhausted_limit>=0)
        );

        ALTER TABLE mutation_receipts ADD COLUMN actor_id BIGINT;
        ALTER TABLE mutation_receipts ADD COLUMN chat_id BIGINT;
        ALTER TABLE mutation_receipts ADD COLUMN bot_id BIGINT;
        ALTER TABLE mutation_receipts ADD COLUMN operation VARCHAR(40);
        ALTER TABLE mutation_receipts ADD COLUMN task_id UUID;
        ALTER TABLE mutation_receipts ADD COLUMN original_generation UUID;
        ALTER TABLE mutation_receipts ADD COLUMN resulting_generation UUID;
        ALTER TABLE mutation_receipts ADD COLUMN outcome VARCHAR(40);
        ALTER TABLE mutation_receipts ADD COLUMN preview_fingerprint VARCHAR(64);
        ALTER TABLE workflow_schedule_bindings ADD COLUMN singleton BOOLEAN DEFAULT true NOT NULL;
        ALTER TABLE workflow_runs ADD COLUMN effective_parameters JSONB DEFAULT '{}'::jsonb NOT NULL;
        ALTER TABLE workflow_runs ADD COLUMN approved_targets JSONB DEFAULT '{}'::jsonb NOT NULL;
        ALTER TABLE workflow_runs ADD COLUMN trigger_instant TIMESTAMP WITH TIME ZONE;
        ALTER TABLE workflow_runs ADD COLUMN reporting_windows JSONB DEFAULT '{}'::jsonb NOT NULL;
        ALTER TABLE workflow_step_runs ADD COLUMN processing_counts JSONB DEFAULT '{}'::jsonb NOT NULL;
        ALTER TABLE email_classifications ADD COLUMN result_id UUID DEFAULT gen_random_uuid() NOT NULL;
        ALTER TABLE email_classifications ADD COLUMN source_id UUID;
        ALTER TABLE email_classifications ADD COLUMN processing_batch_id UUID;
        ALTER TABLE email_classifications ADD COLUMN canonical BOOLEAN DEFAULT true NOT NULL;
        ALTER TABLE email_reply_operations ADD COLUMN source_id UUID;
        ALTER TABLE email_reply_operations ADD COLUMN mailbox_grant_id UUID;
        ALTER TABLE email_reply_operations ADD COLUMN batch_id UUID;
        ALTER TABLE email_reply_message_refs ADD COLUMN source_id UUID;
        ALTER TABLE email_reply_message_refs ADD COLUMN mailbox_grant_id UUID;
        ALTER TABLE email_reply_drafts ADD COLUMN source_id UUID;
        ALTER TABLE email_reply_drafts ADD COLUMN mailbox_grant_id UUID;
    """)
    connection.exec_driver_sql("""
        -- Quiesced cutover. Fail before replacing the key if a legacy result cannot be attributed.
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM email_classifications c LEFT JOIN mail_notification_batches b ON b.id=c.batch_id
                WHERE b.id IS NULL OR (b.task_id,b.account_id,b.uidvalidity) IS DISTINCT FROM
                      (c.task_id,c.account_id,c.uidvalidity) OR c.uid NOT BETWEEN b.scan_from AND b.scan_through
                      OR (b.pending_uids IS NOT NULL AND NOT c.uid=ANY(b.pending_uids))
            ) OR EXISTS (
                SELECT 1 FROM mail_notification_batches b, unnest(b.pending_uids) u
                WHERE u IS NULL OR u NOT BETWEEN b.scan_from AND b.scan_through
            ) THEN
                RAISE EXCEPTION 'orphan classification or invalid UID window';
            END IF;
        END $$;

        INSERT INTO workflow_schedule_approvals
            (generation_id,task_id,definition_id,revision_id,delivery_key,actor_id,chat_id,bot_id,
             effective_parameters,approved_actions,approved_targets,legacy_backfill,cadence,timezone,approved_purposes)
        SELECT g.id,b.task_id,b.definition_id,b.revision_id,NULL,g.actor_id,g.chat_id,g.bot_id,
               '{}',b.approved_actions,'{}',true,
               jsonb_build_object('frequency',t.frequency,'interval_minutes',t.interval_minutes,
                                  'weekday',t.weekday,'local_time',t.local_time),t.time_zone,'[]'
        FROM workflow_schedule_bindings b
        JOIN tasks t ON t.id=b.task_id AND t.task_type='workflow'
        JOIN reminder_delivery_grants g ON (g.task_id,g.id)=(b.task_id,b.grant_id) AND g.action='run_workflow'
        JOIN workflow_definitions d ON d.id=b.definition_id
            AND (d.actor_id,d.chat_id,d.bot_id)=(g.actor_id,g.chat_id,g.bot_id);

        UPDATE workflow_runs SET trigger_instant=created_at WHERE trigger_kind='manual';
        UPDATE workflow_runs r SET trigger_instant=o.due_at FROM scheduled_occurrences o
        WHERE r.occurrence_id=o.id AND r.schedule_task_id=o.task_id AND r.grant_id=o.grant_id;

        -- Never synthesize continuity from the largest UID or an unrelated task.
        WITH candidates AS (
            SELECT e.account_id, s.task_id,s.uidvalidity,s.scanned_through,s.revision,
                   s.observed_uidvalidity,s.reset_uidvalidity,
                   count(s.task_id) OVER (PARTITION BY e.account_id) AS witnesses,
                   row_number() OVER (PARTITION BY e.account_id ORDER BY s.task_id) AS rn
            FROM (SELECT id AS account_id FROM email_accounts) e LEFT JOIN mailbox_sync_state s ON s.account_id=e.account_id
        ), proof AS (
            SELECT s.*,a.authorization_generation,
                CASE WHEN s.witnesses=0 THEN 'missing_cursor'
                     WHEN s.witnesses<>1 OR t.email_account_id IS DISTINCT FROM s.account_id THEN 'cursor_conflict'
                     WHEN EXISTS (SELECT 1 FROM mail_notification_batches b WHERE b.account_id=s.account_id
                          AND (b.task_id<>s.task_id OR b.uidvalidity<>s.uidvalidity OR b.scan_through>s.scanned_through
                            OR (b.pending_uids IS NOT NULL AND b.scan_through<>s.scanned_through)
                            OR (b.pending_uids IS NOT NULL AND b.classification_grant_id IS NOT NULL
                                 AND b.classification_grant_id IS DISTINCT FROM g.id)))
                          THEN 'window_conflict'
                     WHEN s.observed_uidvalidity IS NOT NULL THEN 'namespace_change'
                     WHEN t.state='enabled' AND (g.id IS NULL OR g.held_at IS NOT NULL OR NOT a.enabled
                          OR g.email_account_id IS DISTINCT FROM a.id OR g.account_generation IS DISTINCT FROM a.authorization_generation
                          OR t.owner_id<>g.actor_id OR g.action NOT IN ('email_read_notify','email_classify_notify'))
                          THEN 'authority_gap'
                     WHEN EXISTS (SELECT 1 FROM tasks other WHERE other.email_account_id=s.account_id
                            AND other.state='enabled' AND other.id<>s.task_id) THEN 'owner_conflict'
                END AS reason, t.state='enabled' AS active
            FROM candidates s JOIN email_accounts a ON a.id=s.account_id
            LEFT JOIN tasks t ON t.id=s.task_id
            LEFT JOIN reminder_delivery_grants g ON g.task_id=s.task_id
            WHERE rn=1
        )
        INSERT INTO mailbox_folder_sync(account_id,folder,uidvalidity,scanned_through,revision,
            observed_uidvalidity,reset_uidvalidity,continuity_state,continuity_reason,writer_type,writer_id,
            authorization_generation,writer_epoch)
        SELECT account_id,'INBOX',CASE WHEN witnesses=1 THEN uidvalidity END,
            CASE WHEN witnesses=1 THEN scanned_through ELSE 0 END,
            CASE WHEN witnesses=1 THEN revision ELSE 0 END,
            CASE WHEN witnesses=1 THEN observed_uidvalidity END, CASE WHEN witnesses=1 THEN reset_uidvalidity END,
            CASE WHEN reason IS NULL THEN 'verified' ELSE 'held' END,reason,
            CASE WHEN active AND reason IS NULL THEN 'monitor' END,
            CASE WHEN active AND reason IS NULL THEN task_id END,
            CASE WHEN active AND reason IS NULL THEN authorization_generation END,1
        FROM proof;

        INSERT INTO email_coverage_intervals
            (id,account_id,folder,uidvalidity,period_start,period_end,scan_evidence,coverage_state,reason)
        -- Derive the projection identity from the folder and exact cutover instant.
        -- Downgrade must distinguish an unchanged unknown interval from later evidence.
        SELECT md5(jsonb_build_array(account_id,folder,extract(epoch FROM transaction_timestamp()))::text)::uuid,
            account_id,folder,uidvalidity,NULL,transaction_timestamp(),
            'legacy','unknown',coalesce(continuity_reason,'missing_reception')
        FROM mailbox_folder_sync;

        -- Legacy reply references and outbound jobs linked via drafts establish identity only.
        WITH identities AS (
            SELECT account_id,uidvalidity,unnest(pending_uids) AS uid FROM mail_notification_batches
            UNION SELECT account_id,uidvalidity,uid FROM email_classifications
            UNION SELECT account_id,uidvalidity,uid FROM email_reply_operations WHERE uid IS NOT NULL
            UNION SELECT account_id,uidvalidity,uid FROM email_reply_drafts
            UNION SELECT account_id,uidvalidity,uid FROM email_reply_message_refs
        )
        INSERT INTO email_message_sources(id,account_id,folder,uidvalidity,uid,discovered_at,case_state,case_revision,disposition)
        SELECT gen_random_uuid(),account_id,'INBOX',uidvalidity,uid,transaction_timestamp(),'open',0,'discovered'
        FROM identities;

        UPDATE email_message_sources s SET disposition='pending'
        FROM mail_notification_batches b WHERE b.account_id=s.account_id AND b.uidvalidity=s.uidvalidity
            AND b.pending_uids IS NOT NULL AND s.uid=ANY(b.pending_uids) AND b.classification_grant_id IS NOT NULL;

        UPDATE email_reply_operations r SET source_id=s.id FROM email_message_sources s
        WHERE (r.account_id,r.uidvalidity,r.uid)=(s.account_id,s.uidvalidity,s.uid);
        UPDATE email_reply_message_refs r SET source_id=s.id FROM email_message_sources s
        WHERE (r.account_id,r.uidvalidity,r.uid)=(s.account_id,s.uidvalidity,s.uid);
        UPDATE email_reply_drafts r SET source_id=s.id FROM email_message_sources s
        WHERE (r.account_id,r.uidvalidity,r.uid)=(s.account_id,s.uidvalidity,s.uid);
        UPDATE email_classifications r SET source_id=s.id FROM email_message_sources s
        WHERE (r.account_id,r.uidvalidity,r.uid)=(s.account_id,s.uidvalidity,s.uid);

        -- A terminal result can be equivalent across tasks. Never transfer an in-flight claim.
        WITH groups AS (
            SELECT source_id,count(*) AS records,
                count(DISTINCT (status,category,reason,summary,summary_expires_at,prompt_version_id,model_id)) AS variants,
                bool_and(status IN ('classified','unclassified')) AS terminal
            FROM email_classifications GROUP BY source_id
        ), ranked AS (
            SELECT c.result_id, row_number() OVER (PARTITION BY c.source_id ORDER BY c.task_id) AS priority,
                (records=1 OR (terminal AND variants=1)) AS safe
            FROM email_classifications c JOIN groups g USING(source_id)
        )
        UPDATE email_classifications c SET canonical=(r.safe AND r.priority=1)
        FROM ranked r WHERE r.result_id=c.result_id;

        UPDATE email_message_sources s SET disposition=CASE
            WHEN c.status IN ('classified','unclassified','pending') THEN c.status ELSE 'held' END
        FROM email_classifications c WHERE c.source_id=s.id AND c.canonical;

        UPDATE email_message_sources s SET disposition='held'
        WHERE EXISTS (SELECT 1 FROM email_classifications c WHERE c.source_id=s.id)
          AND NOT EXISTS (SELECT 1 FROM email_classifications c WHERE c.source_id=s.id AND c.canonical);

        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM email_classifications WHERE source_id IS NULL)
                OR (SELECT count(*)<>count(DISTINCT result_id) FROM email_classifications)
            THEN RAISE EXCEPTION 'classification identity mismatch'; END IF;
        END $$;

        ALTER TABLE email_classifications ADD CONSTRAINT uq_legacy_classification UNIQUE(task_id,account_id,uidvalidity,uid);
        ALTER TABLE workflow_schedule_bindings DROP CONSTRAINT uq_workflow_schedule_definition;
    """)
    connection.exec_driver_sql("""
        ALTER TABLE mutation_receipts ADD CONSTRAINT ck_receipt_snapshot CHECK (num_nonnulls(actor_id,chat_id,bot_id,operation,task_id,original_generation,resulting_generation,outcome,preview_fingerprint)=0 OR (actor_id IS NOT NULL AND actor_id>0 AND chat_id IS NOT NULL AND chat_id>0 AND bot_id IS NOT NULL AND bot_id>0 AND operation IS NOT NULL AND length(operation)>0 AND outcome IS NOT NULL AND length(outcome)>0 AND preview_fingerprint IS NOT NULL AND preview_fingerprint ~ '^[0-9a-f]{64}$')) NOT VALID;
        ALTER TABLE workflow_schedule_bindings ADD CONSTRAINT fk_binding_approval FOREIGN KEY(task_id, grant_id, definition_id, revision_id) REFERENCES workflow_schedule_approvals (task_id, generation_id, definition_id, revision_id) NOT VALID;
        CREATE UNIQUE INDEX uq_workflow_schedule_definition ON workflow_schedule_bindings (definition_id) WHERE singleton;
        ALTER TABLE workflow_runs ADD CONSTRAINT ck_run_snapshot CHECK (jsonb_typeof(effective_parameters)='object' AND jsonb_typeof(approved_targets)='object' AND jsonb_typeof(reporting_windows)='object') NOT VALID;
        ALTER TABLE workflow_step_runs ADD CONSTRAINT ck_step_counts CHECK (jsonb_typeof(processing_counts)='object' AND octet_length(processing_counts::text)<=4096 AND NOT jsonb_path_exists(processing_counts, '$.* ? (@.type() != "number" || @ < 0 || @ > 2147483647 || @ != @.floor())')) NOT VALID;
        ALTER TABLE workflow_step_attempts DROP CONSTRAINT ck_workflow_attempt_outcome;
        ALTER TABLE workflow_step_attempts ADD CONSTRAINT ck_workflow_attempt_outcome CHECK (outcome IN ('in_progress','succeeded','temporary_failure','permanent_failure','blocked','abandoned','uncertain','checkpointed') AND (outcome <> 'checkpointed' OR intent_at IS NULL)) NOT VALID;
        ALTER TABLE result_notifications DROP CONSTRAINT ck_result_notification_source;
        ALTER TABLE result_notifications ADD CONSTRAINT ck_result_notification_source CHECK (source_kind IN ('reply_operation','reply_delivery','recovery_ongoing','recovery_success','ai_exhausted') AND locale IN ('en','pl')) NOT VALID;
        ALTER TABLE email_classifications ALTER COLUMN source_id SET NOT NULL;
        ALTER TABLE email_classifications ADD CONSTRAINT ck_classification_origin CHECK ((task_id IS NOT NULL AND batch_id IS NOT NULL AND processing_batch_id IS NULL) OR (task_id IS NULL AND batch_id IS NULL AND processing_batch_id IS NOT NULL)) NOT VALID;
        ALTER TABLE email_classifications ADD CONSTRAINT fk_classification_item FOREIGN KEY(processing_batch_id, source_id) REFERENCES email_processing_items (batch_id, source_id) NOT VALID;
        ALTER TABLE email_classifications ADD CONSTRAINT fk_classification_source FOREIGN KEY(source_id, account_id, uidvalidity, uid) REFERENCES email_message_sources (id, account_id, uidvalidity, uid) NOT VALID;
        ALTER TABLE email_classifications ADD CONSTRAINT uq_classification_source UNIQUE (result_id, source_id);
        CREATE UNIQUE INDEX uq_classification_canonical ON email_classifications (source_id) WHERE canonical;
        ALTER TABLE email_reply_operations ADD CONSTRAINT fk_email_reply_operations_mailbox_grant FOREIGN KEY(mailbox_grant_id) REFERENCES email_mailbox_grants (id) NOT VALID;
        ALTER TABLE email_reply_operations ADD CONSTRAINT ck_operation_authority CHECK ((task_id IS NOT NULL AND monitor_grant_id IS NOT NULL AND mailbox_grant_id IS NULL) OR (task_id IS NULL AND monitor_grant_id IS NULL AND mailbox_grant_id IS NOT NULL)) NOT VALID;
        ALTER TABLE email_reply_operations ADD CONSTRAINT ck_operation_request CHECK ((receipt_key IS NULL)<>(batch_id IS NULL) AND (source_id IS NULL)=(kind='discover') AND (batch_id IS NULL OR kind='draft')) NOT VALID;
        ALTER TABLE email_reply_operations ADD CONSTRAINT fk_operation_item FOREIGN KEY(batch_id, source_id) REFERENCES email_processing_items (batch_id, source_id) NOT VALID;
        ALTER TABLE email_reply_operations ADD CONSTRAINT fk_operation_source FOREIGN KEY(source_id, account_id, uidvalidity, uid) REFERENCES email_message_sources (id, account_id, uidvalidity, uid) NOT VALID;
        ALTER TABLE email_reply_operations ADD CONSTRAINT uq_operation_item UNIQUE (batch_id, source_id);
        ALTER TABLE email_reply_operations ADD CONSTRAINT uq_operation_source UNIQUE (id, source_id);
        ALTER TABLE email_reply_message_refs ALTER COLUMN source_id SET NOT NULL;
        ALTER TABLE email_reply_message_refs ADD CONSTRAINT fk_email_reply_message_refs_mailbox_grant FOREIGN KEY(mailbox_grant_id) REFERENCES email_mailbox_grants (id) NOT VALID;
        ALTER TABLE email_reply_message_refs ADD CONSTRAINT ck_reference_authority CHECK ((task_id IS NOT NULL AND monitor_grant_id IS NOT NULL AND mailbox_grant_id IS NULL) OR (task_id IS NULL AND monitor_grant_id IS NULL AND mailbox_grant_id IS NOT NULL)) NOT VALID;
        ALTER TABLE email_reply_message_refs ADD CONSTRAINT fk_reference_source FOREIGN KEY(source_id, account_id, uidvalidity, uid) REFERENCES email_message_sources (id, account_id, uidvalidity, uid) NOT VALID;
        ALTER TABLE email_reply_drafts ALTER COLUMN source_id SET NOT NULL;
        ALTER TABLE email_reply_drafts ADD CONSTRAINT fk_email_reply_drafts_mailbox_grant FOREIGN KEY(mailbox_grant_id) REFERENCES email_mailbox_grants (id) NOT VALID;
        ALTER TABLE email_reply_drafts ADD CONSTRAINT ck_draft_authority CHECK ((task_id IS NOT NULL AND monitor_grant_id IS NOT NULL AND mailbox_grant_id IS NULL) OR (task_id IS NULL AND monitor_grant_id IS NULL AND mailbox_grant_id IS NOT NULL)) NOT VALID;
        ALTER TABLE email_reply_drafts ADD CONSTRAINT fk_draft_source FOREIGN KEY(source_id, account_id, uidvalidity, uid) REFERENCES email_message_sources (id, account_id, uidvalidity, uid) NOT VALID;
        ALTER TABLE email_reply_drafts ADD CONSTRAINT uq_draft_source UNIQUE (id, source_id);
    """)
    connection.exec_driver_sql("""
        ALTER TABLE mutation_receipts VALIDATE CONSTRAINT ck_receipt_snapshot;
        ALTER TABLE workflow_schedule_bindings VALIDATE CONSTRAINT fk_binding_approval;
        ALTER TABLE workflow_runs VALIDATE CONSTRAINT ck_run_snapshot;
        ALTER TABLE workflow_step_runs VALIDATE CONSTRAINT ck_step_counts;
        ALTER TABLE workflow_step_attempts VALIDATE CONSTRAINT ck_workflow_attempt_outcome;
        ALTER TABLE result_notifications VALIDATE CONSTRAINT ck_result_notification_source;
        ALTER TABLE email_classifications VALIDATE CONSTRAINT ck_classification_origin;
        ALTER TABLE email_classifications VALIDATE CONSTRAINT fk_classification_item;
        ALTER TABLE email_classifications VALIDATE CONSTRAINT fk_classification_source;
        ALTER TABLE email_reply_operations VALIDATE CONSTRAINT fk_email_reply_operations_mailbox_grant;
        ALTER TABLE email_reply_operations VALIDATE CONSTRAINT ck_operation_authority;
        ALTER TABLE email_reply_operations VALIDATE CONSTRAINT ck_operation_request;
        ALTER TABLE email_reply_operations VALIDATE CONSTRAINT fk_operation_item;
        ALTER TABLE email_reply_operations VALIDATE CONSTRAINT fk_operation_source;
        ALTER TABLE email_reply_message_refs VALIDATE CONSTRAINT fk_email_reply_message_refs_mailbox_grant;
        ALTER TABLE email_reply_message_refs VALIDATE CONSTRAINT ck_reference_authority;
        ALTER TABLE email_reply_message_refs VALIDATE CONSTRAINT fk_reference_source;
        ALTER TABLE email_reply_drafts VALIDATE CONSTRAINT fk_email_reply_drafts_mailbox_grant;
        ALTER TABLE email_reply_drafts VALIDATE CONSTRAINT ck_draft_authority;
        ALTER TABLE email_reply_drafts VALIDATE CONSTRAINT fk_draft_source;
    """)
    connection.exec_driver_sql("""
        ALTER TABLE email_classifications DROP CONSTRAINT email_classifications_pkey;
        ALTER TABLE email_classifications ADD PRIMARY KEY(result_id);
        ALTER TABLE email_classifications ALTER COLUMN task_id DROP NOT NULL, ALTER COLUMN batch_id DROP NOT NULL;
        ALTER TABLE email_reply_operations ALTER COLUMN receipt_key DROP NOT NULL;
        ALTER TABLE email_reply_operations ALTER COLUMN task_id DROP NOT NULL, ALTER COLUMN monitor_grant_id DROP NOT NULL;
        ALTER TABLE email_reply_message_refs ALTER COLUMN task_id DROP NOT NULL, ALTER COLUMN monitor_grant_id DROP NOT NULL;
        ALTER TABLE email_reply_drafts ALTER COLUMN task_id DROP NOT NULL, ALTER COLUMN monitor_grant_id DROP NOT NULL;
    """)
    connection.exec_driver_sql("""
        CREATE TABLE email_notice_items (
            actor_id BIGINT NOT NULL,
            chat_id BIGINT NOT NULL,
            bot_id BIGINT NOT NULL,
            source_id UUID NOT NULL,
            purpose VARCHAR(24) NOT NULL,
            discriminator VARCHAR(64) NOT NULL,
            run_id UUID,
            producer_position INTEGER,
            consumer_position INTEGER,
            legacy_batch_id UUID,
            grant_generation UUID NOT NULL,
            destination BIGINT NOT NULL,
            classification_id UUID,
            draft_id UUID,
            draft_revision BIGINT,
            group_token UUID,
            claim_token UUID,
            lease_until TIMESTAMP WITH TIME ZONE,
            ready_at TIMESTAMP WITH TIME ZONE,
            intent_at TIMESTAMP WITH TIME ZONE,
            state VARCHAR(16) NOT NULL,
            delivery_reference VARCHAR(128),
            reason VARCHAR(48),
            PRIMARY KEY (actor_id, chat_id, bot_id, source_id, purpose, discriminator),
            CONSTRAINT ck_notice_scope CHECK (actor_id > 0 AND chat_id > 0 AND bot_id > 0),
            FOREIGN KEY(run_id, producer_position) REFERENCES workflow_step_runs (run_id, position),
            FOREIGN KEY(run_id, consumer_position) REFERENCES workflow_step_runs (run_id, position),
            FOREIGN KEY(draft_id, source_id) REFERENCES email_reply_drafts (id, source_id),
            CONSTRAINT ck_notice_origin CHECK (destination=chat_id AND ((legacy_batch_id IS NOT NULL AND purpose='classification' AND num_nonnulls(run_id,producer_position,consumer_position)=0) OR (legacy_batch_id IS NULL AND num_nonnulls(run_id,producer_position,consumer_position)=3))),
            CONSTRAINT ck_notice_result CHECK ((purpose='classification' AND discriminator='attention' AND classification_id IS NOT NULL AND draft_id IS NULL AND draft_revision IS NULL) OR (purpose='draft_ready' AND draft_id IS NOT NULL AND draft_revision IS NOT NULL AND draft_revision>0 AND discriminator=draft_id::text || '/' || draft_revision::text AND classification_id IS NULL) OR (purpose='overdue' AND discriminator ~ '^[1-9][0-9]{0,3}$' AND num_nonnulls(classification_id,draft_id,draft_revision)=0)),
            CONSTRAINT ck_notice_lifecycle CHECK (state IN ('pending','claimed','dispatching','delivered','failed','uncertain','suppressed') AND (claim_token IS NULL)=(lease_until IS NULL) AND (state NOT IN ('dispatching','uncertain','delivered') OR (group_token IS NOT NULL AND intent_at IS NOT NULL))),
            FOREIGN KEY(source_id) REFERENCES email_message_sources (id),
            FOREIGN KEY(legacy_batch_id) REFERENCES mail_notification_batches (id)
        );
        CREATE INDEX ix_notice_authority ON email_notice_items (grant_generation, state);
        CREATE INDEX ix_notice_recovery ON email_notice_items (state, ready_at) WHERE state IN ('pending','claimed','dispatching','uncertain');

        CREATE TABLE email_ai_attempts (
            dispatch_id UUID NOT NULL,
            purpose VARCHAR(24) NOT NULL,
            classification_id UUID,
            reply_operation_id UUID,
            attempt_number INTEGER NOT NULL,
            day_id UUID NOT NULL,
            source_id UUID NOT NULL,
            run_id UUID,
            step_position INTEGER,
            prompt_version_id BIGINT NOT NULL,
            claim_token UUID NOT NULL,
            reserved_at TIMESTAMP WITH TIME ZONE NOT NULL,
            intent_at TIMESTAMP WITH TIME ZONE,
            state VARCHAR(12) NOT NULL,
            evidence_code VARCHAR(48),
            settled_at TIMESTAMP WITH TIME ZONE,
            input_tokens BIGINT,
            output_tokens BIGINT,
            total_tokens BIGINT,
            PRIMARY KEY (dispatch_id),
            FOREIGN KEY(day_id, purpose) REFERENCES ai_allowance_days (id, purpose),
            FOREIGN KEY(run_id, step_position) REFERENCES workflow_step_runs (run_id, position),
            FOREIGN KEY(classification_id, source_id) REFERENCES email_classifications (result_id, source_id),
            FOREIGN KEY(reply_operation_id, source_id) REFERENCES email_reply_operations (id, source_id),
            CONSTRAINT uq_attempt_classification UNIQUE (classification_id, attempt_number),
            CONSTRAINT uq_attempt_drafting UNIQUE (reply_operation_id, attempt_number),
            CONSTRAINT ck_ai_origin CHECK (attempt_number>0 AND (run_id IS NULL)=(step_position IS NULL) AND ((purpose='classification' AND classification_id IS NOT NULL AND reply_operation_id IS NULL) OR (purpose='automated_drafting' AND classification_id IS NULL AND reply_operation_id IS NOT NULL AND run_id IS NOT NULL))),
            CONSTRAINT ck_ai_evidence CHECK (state IN ('reserved','permitted','observed','unknown','released') AND (state='released' OR (intent_at IS NULL)=(state='reserved')) AND (settled_at IS NOT NULL)=(state IN ('observed','unknown','released')) AND intent_at>=reserved_at AND settled_at>=reserved_at AND settled_at>=intent_at AND input_tokens>=0 AND output_tokens>=0 AND total_tokens>=0 AND evidence_code ~ '^[a-z0-9_]+$'),
            FOREIGN KEY(source_id) REFERENCES email_message_sources (id),
            FOREIGN KEY(prompt_version_id) REFERENCES email_prompt_versions (id)
        );
        CREATE INDEX ix_ai_run ON email_ai_attempts (run_id, step_position);
        CREATE INDEX ix_ai_unsettled ON email_ai_attempts (reserved_at, dispatch_id) WHERE state IN ('reserved','permitted');
        CREATE INDEX ix_allowance_usage ON email_ai_attempts (day_id, state);
    """)
    connection.exec_driver_sql("""
        -- Only a result that existed before dispatch can have been part of an attention group.
        -- Use the originating grant scope. A replacement grant is never evidence of authority.
        -- Attempt numbers are occurrence-local. A later occurrence can send
        -- the original batch. Recovery may have sent just a count, even when
        -- all classifications were complete. Such a receipt proves no attention.
        ANALYZE email_classifications;
        ANALYZE email_message_sources;
        WITH membership AS (
            SELECT batch_id,count(*) AS members,max(finished_at) AS last_finished
            FROM email_classifications
            WHERE status IN ('classified','unclassified') AND finished_at IS NOT NULL
            GROUP BY batch_id
        ), attempts AS (
            SELECT DISTINCT ON (batch_id) batch_id,dispatch_token,provider_reference,started_at,status,
                count(*) OVER (PARTITION BY batch_id) AS attempts,
                min(started_at) OVER (PARTITION BY batch_id) AS first_attempt,
                count(*) FILTER (WHERE status<>'temporary_rejection') OVER (PARTITION BY batch_id) AS possible_sends
            FROM execution_attempts WHERE batch_id IS NOT NULL
            ORDER BY batch_id,started_at DESC,dispatch_token
        ), evidence AS (
            SELECT c.source_id,c.result_id,b.id AS batch_id,b.classification_grant_id AS generation,
                g.actor_id,g.chat_id,g.bot_id,coalesce(a.started_at,b.first_dispatch_at) AS first_dispatch_at,
                a.dispatch_token,a.provider_reference,
                CASE WHEN b.status='delivered' AND a.status='delivered' AND c.finished_at<=a.started_at
                          AND a.attempts=b.attempt_count AND a.possible_sends=1
                          AND a.first_attempt=b.first_dispatch_at
                          AND NOT EXISTS (
                              SELECT 1 FROM email_recovery_episodes e
                              WHERE e.task_id=b.task_id AND e.grant_id=b.classification_grant_id
                                AND e.operation='classification' AND e.first_failed_at<=a.started_at
                                AND (e.state='stopped' OR e.closed_at IS NULL OR e.closed_at>=a.started_at))
                          -- Terminal batches have erased pending_uids. Only a full
                          -- window plus distinct in-range legacy keys proves the set.
                          AND b.message_count=b.scan_through-b.scan_from+1
                          AND c.canonical AND b.message_count=m.members AND m.last_finished<=a.started_at
                          THEN 'delivered'
                     WHEN b.status IN ('uncertain','dispatching','delivered') THEN 'uncertain'
                     WHEN b.status='pending' AND b.first_dispatch_at IS NOT NULL
                          AND (a.attempts IS DISTINCT FROM b.attempt_count OR a.possible_sends<>0)
                          THEN 'uncertain'
                     WHEN b.status='pending' AND c.canonical AND g.held_at IS NULL THEN 'pending'
                     ELSE 'suppressed' END AS state
            FROM email_classifications c JOIN mail_notification_batches b ON b.id=c.batch_id
            JOIN reminder_delivery_grants g ON (g.task_id,g.id)=(b.task_id,b.classification_grant_id)
                AND g.email_account_id=b.account_id AND g.action='email_classify_notify'
            LEFT JOIN attempts a ON a.batch_id=b.id
            LEFT JOIN membership m ON m.batch_id=b.id
            WHERE c.category IN ('important','requires_response')
              AND (b.first_dispatch_at IS NULL OR a.started_at IS NULL OR c.finished_at<=a.started_at)
        ), fences AS (
            SELECT DISTINCT ON (actor_id,chat_id,bot_id,source_id) * FROM evidence
            ORDER BY actor_id,chat_id,bot_id,source_id,
                CASE state WHEN 'delivered' THEN 0 WHEN 'uncertain' THEN 1 WHEN 'suppressed' THEN 2 ELSE 3 END,batch_id
        )
        INSERT INTO email_notice_items(actor_id,chat_id,bot_id,source_id,purpose,discriminator,legacy_batch_id,
            grant_generation,destination,classification_id,group_token,intent_at,state,delivery_reference,reason)
        SELECT actor_id,chat_id,bot_id,source_id,'classification','attention',batch_id,
            generation,chat_id,result_id,
            CASE WHEN first_dispatch_at IS NOT NULL THEN coalesce(dispatch_token,batch_id) END,
            first_dispatch_at,state,provider_reference,
            CASE WHEN state IN ('uncertain','suppressed') THEN 'legacy_hold' END
        FROM fences;

        -- Validate the complete projection in one set operation. Checking this
        -- composite FK per inserted notice dominates populated upgrades.
        ALTER TABLE email_notice_items ADD FOREIGN KEY (classification_id, source_id)
            REFERENCES email_classifications (result_id, source_id);

        -- A destroyed grant or erased membership cannot establish a new delivery permission.
        -- Each historical scan spans at most 256 UIDs. Seek that range on
        -- uq_source_identity instead of joining every pair in the mailbox.
        WITH held AS (
            SELECT candidate.id
            FROM mail_notification_batches b
            CROSS JOIN LATERAL (
                SELECT id FROM email_message_sources
                WHERE account_id=b.account_id AND folder='INBOX' AND uidvalidity=b.uidvalidity
                    AND uid BETWEEN b.scan_from AND b.scan_through LIMIT 256
            ) candidate
            LEFT JOIN email_classifications c ON c.batch_id=b.id AND c.source_id=candidate.id
            LEFT JOIN email_notice_items n ON n.classification_id=c.result_id
            WHERE b.classification_grant_id IS NOT NULL AND b.first_dispatch_at IS NOT NULL
              AND (c.category IN ('spam','informational') OR c.finished_at>b.first_dispatch_at
                   OR n.classification_id IS NOT NULL) IS NOT TRUE
        )
        UPDATE email_message_sources s SET disposition='held' FROM held WHERE s.id=held.id;
    """)
    connection.exec_driver_sql(
        """
        -- Compatibility for 017 writers. Never move a scan watermark during reply discovery.
        CREATE FUNCTION legacy_message_source() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $fn$
        BEGIN
            IF TG_TABLE_NAME='email_classifications' THEN
                IF NOT NEW.canonical THEN
                    RAISE EXCEPTION 'noncanonical rows are historical only' USING ERRCODE='23514';
                END IF;
                IF NEW.task_id IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM @.mail_notification_batches b
                    WHERE (b.id,b.task_id,b.account_id,b.uidvalidity)=
                        (NEW.batch_id,NEW.task_id,NEW.account_id,NEW.uidvalidity)
                        AND NEW.uid BETWEEN b.scan_from AND b.scan_through
                        AND b.status='pending' AND b.classification_grant_id IS NOT NULL
                        AND NEW.uid=ANY(b.pending_uids)
                    FOR SHARE OF b NOWAIT
                ) THEN RAISE EXCEPTION 'invalid legacy origin' USING ERRCODE='23514'; END IF;
                IF NEW.processing_batch_id IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM @.email_processing_items i
                    WHERE (i.batch_id,i.source_id,i.purpose)=(NEW.processing_batch_id,NEW.source_id,'classification')
                ) THEN RAISE EXCEPTION 'invalid classification origin' USING ERRCODE='23514'; END IF;
            ELSIF TG_TABLE_NAME='email_reply_operations' THEN
                IF NEW.batch_id IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM @.email_processing_items i
                    JOIN @.email_processing_batches b ON b.id=i.batch_id
                    JOIN @.workflow_runs r ON r.id=b.run_id
                    JOIN @.email_message_sources s ON s.id=i.source_id
                    JOIN @.email_accounts a ON a.id=b.account_id
                    JOIN @.email_mailbox_grants g ON g.id=b.grant_generation
                    JOIN @.email_reply_ai_grants ai ON ai.id=NEW.reply_ai_grant_id
                    WHERE (i.batch_id,i.source_id,i.purpose)=(NEW.batch_id,NEW.source_id,'drafting')
                      AND i.disposition IN ('pending','claimed') AND s.case_state='open'
                      AND NEW.state='queued' AND NEW.eligible_until>clock_timestamp()
                      AND a.enabled AND a.authorization_generation=NEW.account_generation
                      AND (b.account_id,b.folder,b.grant_generation)=(NEW.account_id,NEW.mailbox,NEW.mailbox_grant_id)
                      AND (b.actor_id,b.chat_id,b.bot_id)=(NEW.actor_id,NEW.chat_id,NEW.bot_id)
                      AND (r.actor_id,r.chat_id,r.bot_id)=(b.actor_id,b.chat_id,b.bot_id)
                      AND r.status IN ('queued','running','waiting_retry')
                      AND (g.actor_id,g.chat_id,g.bot_id,g.account_id,g.account_generation,g.folder)=
                          (b.actor_id,b.chat_id,b.bot_id,b.account_id,NEW.account_generation,b.folder)
                      AND g.action='read' AND g.revoked_at IS NULL AND g.activated_at<=clock_timestamp()
                      AND (ai.actor_id,ai.chat_id,ai.bot_id,ai.account_id,ai.account_generation,ai.mailbox)=
                          (g.actor_id,g.chat_id,g.bot_id,g.account_id,g.account_generation,g.folder)
                      AND ai.revoked_at IS NULL AND ai.activated_at<=clock_timestamp()
                      AND r.approved_targets->'drafting' @> jsonb_build_array(
                          jsonb_build_object('read',g.id,'reply_ai',ai.id))
                      AND (r.trigger_kind='manual' OR EXISTS (
                          SELECT 1 FROM @.workflow_schedule_bindings live
                          JOIN @.workflow_schedule_approvals approval ON approval.generation_id=live.grant_id
                          JOIN @.reminder_delivery_grants recurring ON recurring.id=live.grant_id AND recurring.task_id=live.task_id
                          JOIN @.tasks t ON t.id=live.task_id
                          WHERE (live.task_id,live.grant_id,live.definition_id,live.revision_id)=
                              (r.schedule_task_id,r.grant_id,r.definition_id,r.revision_id)
                            AND t.state='enabled' AND recurring.held_at IS NULL AND recurring.action='run_workflow'
                            AND (recurring.actor_id,recurring.chat_id,recurring.bot_id)=(r.actor_id,r.chat_id,r.bot_id)
                            AND (approval.actor_id,approval.chat_id,approval.bot_id)=(r.actor_id,r.chat_id,r.bot_id)
                            AND approval.approved_targets=r.approved_targets AND approval.approved_purposes ? 'drafting'
                          FOR SHARE OF t,recurring,live NOWAIT))
                    FOR SHARE OF r,a,g,ai,s,b,i NOWAIT
                ) THEN RAISE EXCEPTION 'invalid drafting origin' USING ERRCODE='23514'; END IF;
            END IF;
            IF NEW.source_id IS NULL AND NEW.task_id IS NOT NULL AND NEW.uid IS NOT NULL THEN
                INSERT INTO @.mailbox_folder_sync
                    (account_id,folder,scanned_through,revision,continuity_state,continuity_reason,writer_epoch)
                VALUES (NEW.account_id,'INBOX',0,0,'held','unverified_legacy',0) ON CONFLICT DO NOTHING;
                INSERT INTO @.email_message_sources
                    (id,account_id,folder,uidvalidity,uid,discovered_at,case_state,case_revision,disposition)
                VALUES (gen_random_uuid(),NEW.account_id,'INBOX',NEW.uidvalidity,NEW.uid,
                    clock_timestamp(),'open',0,'discovered') ON CONFLICT DO NOTHING;
                SELECT id INTO STRICT NEW.source_id FROM @.email_message_sources
                WHERE account_id=NEW.account_id AND folder='INBOX' AND uidvalidity=NEW.uidvalidity AND uid=NEW.uid;
            END IF;
            RETURN NEW;
        END $fn$;
        REVOKE ALL ON FUNCTION legacy_message_source() FROM PUBLIC;
        CREATE TRIGGER legacy_source BEFORE INSERT ON email_reply_operations
            FOR EACH ROW EXECUTE FUNCTION legacy_message_source();
        CREATE TRIGGER legacy_source BEFORE INSERT ON email_reply_message_refs
            FOR EACH ROW EXECUTE FUNCTION legacy_message_source();
        CREATE TRIGGER legacy_source BEFORE INSERT ON email_reply_drafts
            FOR EACH ROW EXECUTE FUNCTION legacy_message_source();
        CREATE TRIGGER legacy_source BEFORE INSERT ON email_classifications
            FOR EACH ROW EXECUTE FUNCTION legacy_message_source();

        -- These checks concern immutable identities. The caller still locks and
        -- revalidates live grants, source eligibility and the shared run budget.
        CREATE FUNCTION verify_batch_member() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM @.email_processing_batches b
                JOIN @.email_message_sources s ON (s.account_id,s.folder)=(b.account_id,b.folder)
                WHERE b.id=NEW.batch_id AND s.id=NEW.source_id AND NEW.ordinal<=b.selection_limit
            ) THEN RAISE EXCEPTION 'invalid batch membership' USING ERRCODE='23514'; END IF;
            RETURN NEW;
        END $fn$;
        REVOKE ALL ON FUNCTION verify_batch_member() FROM PUBLIC;
        CREATE TRIGGER verify_batch_member BEFORE INSERT OR UPDATE OF source_id,batch_id,ordinal
            ON email_processing_items FOR EACH ROW EXECUTE FUNCTION verify_batch_member();

        CREATE FUNCTION lock_mailbox_grant(
            requested uuid, actor bigint, chat bigint, bot bigint, account uuid, generation bigint, permission text
        ) RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $fn$
            SELECT EXISTS (SELECT 1 FROM @.email_mailbox_grants g
                WHERE g.id=requested AND g.actor_id=actor AND g.chat_id=chat AND g.bot_id=bot
                AND g.account_id=account AND g.account_generation=generation AND g.folder='INBOX'
                AND g.action=permission AND g.revoked_at IS NULL
                AND EXISTS (SELECT 1 FROM @.email_accounts a WHERE a.id=g.account_id
                    AND a.enabled AND a.authorization_generation=g.account_generation)
                FOR UPDATE)
        $fn$;
        REVOKE ALL ON FUNCTION lock_mailbox_grant(uuid,bigint,bigint,bigint,uuid,bigint,text) FROM PUBLIC;

        -- The caller owns task, grant and occurrence locks. This operation only
        -- removes a paused binding which still has the expected held generation.
        CREATE FUNCTION retire_paused_binding(task uuid, generation uuid, actor bigint, chat bigint, bot bigint)
        RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $fn$
            WITH retired AS (
                DELETE FROM @.workflow_schedule_bindings b
                USING @.tasks t, @.reminder_delivery_grants g, @.workflow_definitions d
                WHERE b.task_id=task AND b.grant_id IS NULL AND t.id=b.task_id
                    AND t.owner_id=actor AND t.state='paused' AND t.task_type='workflow'
                    AND g.task_id=t.id AND g.id=generation AND g.held_at IS NOT NULL AND g.action='run_workflow'
                    AND (g.actor_id,g.chat_id,g.bot_id)=(actor,chat,bot)
                    AND d.id=b.definition_id AND (d.actor_id,d.chat_id,d.bot_id)=(actor,chat,bot)
                RETURNING b.task_id
            ) SELECT EXISTS (SELECT 1 FROM retired)
        $fn$;
        REVOKE ALL ON FUNCTION retire_paused_binding(uuid,uuid,bigint,bigint,bigint) FROM PUBLIC;

        CREATE FUNCTION lock_allowance_policy(actor bigint, chat bigint, bot bigint, capability text)
        RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $fn$
            SELECT EXISTS (SELECT 1 FROM @.ai_allowance_policies p
                WHERE (p.actor_id,p.chat_id,p.bot_id,p.purpose)=(actor,chat,bot,capability) FOR UPDATE)
        $fn$;
        REVOKE ALL ON FUNCTION lock_allowance_policy(bigint,bigint,bigint,text) FROM PUBLIC;

        CREATE FUNCTION preserve_revocation() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
        BEGIN
            IF OLD.revoked_at IS NOT NULL AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at
            THEN RAISE EXCEPTION 'immutable revocation' USING ERRCODE='23514'; END IF;
            RETURN NEW;
        END $fn$;
        REVOKE ALL ON FUNCTION preserve_revocation() FROM PUBLIC;
        CREATE TRIGGER preserve_revocation BEFORE UPDATE OF revoked_at
            ON email_mailbox_grants FOR EACH ROW EXECUTE FUNCTION preserve_revocation();

        CREATE FUNCTION protect_first_exhaustion() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
        BEGIN
            IF OLD.first_exhausted_at IS NOT NULL AND
                (NEW.first_exhausted_at,NEW.exhausted_limit) IS DISTINCT FROM
                (OLD.first_exhausted_at,OLD.exhausted_limit)
            THEN RAISE EXCEPTION 'immutable first exhaustion' USING ERRCODE='23514'; END IF;
            RETURN NEW;
        END $fn$;
        REVOKE ALL ON FUNCTION protect_first_exhaustion() FROM PUBLIC;
        CREATE TRIGGER protect_first_exhaustion BEFORE UPDATE OF first_exhausted_at,exhausted_limit
            ON ai_allowance_days FOR EACH ROW EXECUTE FUNCTION protect_first_exhaustion();

        CREATE FUNCTION verify_allowance_notice() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path=pg_catalog AS $fn$
        BEGIN
            -- Only the accounting owner can publish this kind. Normal reply
            -- and recovery inserts retain their existing runtime privileges.
            IF NEW.source_kind<>'ai_exhausted' THEN RETURN NEW; END IF;
            IF current_user<>pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid=TG_RELID))
            THEN RAISE EXCEPTION 'accounting publication required' USING ERRCODE='42501'; END IF;
            IF NOT EXISTS (
                SELECT 1 FROM @.ai_allowance_days d WHERE d.id=NEW.source_id AND d.first_exhausted_at IS NOT NULL
                    AND (d.actor_id,d.chat_id,d.bot_id)=(NEW.actor_id,NEW.chat_id,NEW.bot_id)
            ) THEN RAISE EXCEPTION 'missing original exhaustion event' USING ERRCODE='23514'; END IF;
            RETURN NEW;
        END $fn$;
        REVOKE ALL ON FUNCTION verify_allowance_notice() FROM PUBLIC;
        CREATE TRIGGER verify_allowance_notice BEFORE INSERT OR UPDATE OF source_kind,source_id,actor_id,chat_id,bot_id
            ON result_notifications FOR EACH ROW EXECUTE FUNCTION verify_allowance_notice();
    """.replace("@.", namespace + ".")
    )
    if (
        schema == "public"
        and connection.exec_driver_sql(
            "SELECT to_regrole('eshopi_bot') IS NOT NULL AND to_regrole('eshopi_worker') IS NOT NULL"
        ).scalar_one()
    ):
        connection.exec_driver_sql("""
            GRANT SELECT ON public.alembic_version TO eshopi_bot, eshopi_worker;
            GRANT SELECT ON public.workflow_schedule_approvals, public.email_mailbox_grants,
                public.mailbox_folder_sync, public.email_message_sources, public.email_case_events,
                public.ai_allowance_days, public.ai_allowance_policies TO eshopi_bot, eshopi_worker;
            GRANT EXECUTE ON FUNCTION public.lock_mailbox_grant(uuid,bigint,bigint,bigint,uuid,bigint,text)
                TO eshopi_bot, eshopi_worker;
            GRANT INSERT (effective_parameters,approved_targets,reporting_windows,trigger_instant)
                ON public.workflow_runs TO eshopi_bot, eshopi_worker;
            GRANT INSERT ON public.workflow_schedule_approvals, public.email_case_events, public.email_mailbox_grants TO eshopi_bot;
            GRANT EXECUTE ON FUNCTION public.retire_paused_binding(uuid,uuid,bigint,bigint,bigint) TO eshopi_bot;
            GRANT EXECUTE ON FUNCTION public.lock_allowance_policy(bigint,bigint,bigint,text) TO eshopi_worker;
            REVOKE UPDATE ON public.result_notifications FROM eshopi_bot;
            GRANT UPDATE (state,claim_token,lease_until,dispatch_at,view_id,safe_reason,settled_at)
                ON public.result_notifications TO eshopi_bot;
            GRANT UPDATE (revoked_at) ON public.email_mailbox_grants TO eshopi_bot;
            GRANT SELECT (processing_counts) ON public.workflow_step_runs TO eshopi_bot;
            GRANT UPDATE (case_state,case_revision) ON public.email_message_sources TO eshopi_bot;
            GRANT INSERT ON public.mailbox_folder_sync TO eshopi_bot, eshopi_worker;
            GRANT UPDATE (reset_uidvalidity,revision,writer_type,writer_id,authorization_generation,writer_epoch,scan_claim_token,scan_deadline)
                ON public.mailbox_folder_sync TO eshopi_bot;
            GRANT SELECT (run_id,producer_position,consumer_position,state,reason,grant_generation)
                ON public.email_notice_items TO eshopi_bot;
            GRANT SELECT (run_id,step_position,state,day_id,input_tokens,output_tokens,total_tokens)
                ON public.email_ai_attempts TO eshopi_bot;
            GRANT UPDATE (processing_counts) ON public.workflow_step_runs TO eshopi_worker;
            GRANT UPDATE (uidvalidity,scanned_through,revision,observed_uidvalidity,reset_uidvalidity,
                continuity_state,continuity_reason,writer_type,writer_id,authorization_generation,writer_epoch,scan_claim_token,scan_deadline)
                ON public.mailbox_folder_sync TO eshopi_worker;
            REVOKE INSERT ON public.email_message_sources FROM eshopi_worker;
            GRANT INSERT (id,account_id,folder,uidvalidity,uid,received_at,discovered_at,disposition,parent_source_id)
                ON public.email_message_sources TO eshopi_worker;
            REVOKE INSERT ON public.email_reply_operations, public.ai_allowance_days FROM eshopi_worker;
            GRANT INSERT (id,actor_id,chat_id,bot_id,account_id,account_generation,mailbox,mailbox_grant_id,
                batch_id,source_id,uidvalidity,uid,reply_ai_grant_id,kind,state,created_at,eligible_until)
                ON public.email_reply_operations TO eshopi_worker;
            REVOKE UPDATE ON public.email_classifications FROM eshopi_worker;
            GRANT UPDATE (status,category,reason,summary,summary_expires_at,attempt_count,first_attempt_at,
                ready_at,attempt_token,finished_at,model_id,model_duration_ms,prompt_version_id)
                ON public.email_classifications TO eshopi_worker;
            GRANT INSERT (id,actor_id,chat_id,bot_id,purpose,utc_date) ON public.ai_allowance_days TO eshopi_worker;
            GRANT UPDATE (received_at,disposition,parent_source_id) ON public.email_message_sources TO eshopi_worker;
            GRANT SELECT, INSERT ON public.email_processing_batches, public.email_processing_items,
                public.email_notice_items, public.email_coverage_intervals, public.email_ai_attempts TO eshopi_worker;
            GRANT UPDATE (stage) ON public.email_processing_batches TO eshopi_worker;
            GRANT UPDATE (disposition,ready_at,claim_token,lease_until,stage_evidence)
                ON public.email_processing_items TO eshopi_worker;
            GRANT UPDATE (group_token,claim_token,lease_until,ready_at,intent_at,state,delivery_reference,reason)
                ON public.email_notice_items TO eshopi_worker;
            REVOKE UPDATE (first_exhausted_at,exhausted_limit) ON public.ai_allowance_days FROM eshopi_worker;
            GRANT UPDATE (intent_at,state,evidence_code,settled_at,input_tokens,output_tokens,total_tokens)
                ON public.email_ai_attempts TO eshopi_worker;
        """)


def downgrade() -> None:
    connection = op.get_bind()
    connection.exec_driver_sql("""
        -- Fail fast if an active writer could invalidate the proof. Alembic
        -- retains these locks through conversion in this same transaction.
        LOCK TABLE tasks, reminder_delivery_grants, scheduled_occurrences, mutation_receipts,
            workflow_definition_revisions, workflow_schedule_bindings, workflow_schedule_approvals,
            workflow_runs, workflow_step_runs, workflow_step_attempts, email_accounts,
            mailbox_sync_state, mailbox_folder_sync, email_mailbox_grants, email_message_sources,
            email_coverage_intervals, email_processing_batches, email_processing_items,
            email_classifications, email_reply_operations, email_reply_message_refs, email_reply_drafts,
            email_case_events, email_notice_items, ai_allowance_policies, ai_allowance_policy_changes,
            ai_allowance_days, email_ai_attempts, result_notifications IN ACCESS EXCLUSIVE MODE NOWAIT;
        -- An untouched count-only projection can be rebuilt from 0016. Any
        -- independent evidence or mismatch requires an operational handoff instead.
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM workflow_definition_revisions WHERE format_version<>1)
               OR EXISTS (SELECT 1 FROM workflow_schedule_bindings WHERE NOT singleton)
               OR EXISTS (SELECT 1 FROM workflow_schedule_approvals)
               OR EXISTS (SELECT 1 FROM workflow_runs WHERE effective_parameters<>'{}' OR approved_targets<>'{}' OR reporting_windows<>'{}'
                    OR (trigger_instant IS NOT NULL AND trigger_instant IS DISTINCT FROM
                        CASE WHEN trigger_kind='manual' THEN created_at ELSE (SELECT due_at FROM scheduled_occurrences o WHERE o.id=occurrence_id) END))
               OR EXISTS (SELECT 1 FROM workflow_step_runs WHERE processing_counts<>'{}')
               OR EXISTS (SELECT 1 FROM workflow_step_attempts WHERE outcome='checkpointed')
               OR EXISTS (SELECT 1 FROM mutation_receipts WHERE operation IS NOT NULL)
               OR EXISTS (SELECT 1 FROM email_mailbox_grants)
               OR EXISTS (SELECT 1 FROM email_message_sources)
               OR EXISTS (SELECT 1 FROM email_coverage_intervals
                          WHERE scan_evidence<>'legacy' OR coverage_state<>'unknown' OR period_start IS NOT NULL
                             OR id<>md5(jsonb_build_array(account_id,folder,extract(epoch FROM period_end))::text)::uuid)
               OR (SELECT count(*) FROM email_coverage_intervals)<>(SELECT count(*) FROM mailbox_folder_sync)
               OR EXISTS (SELECT 1 FROM email_processing_batches)
               OR EXISTS (SELECT 1 FROM result_notifications WHERE source_kind='ai_exhausted')
               OR EXISTS (
                   SELECT 1 FROM mailbox_folder_sync f
                   WHERE f.writer_epoch<>1 OR f.scan_claim_token IS NOT NULL
                      OR (SELECT count(*) FROM email_coverage_intervals i
                          WHERE i.account_id=f.account_id AND i.uidvalidity IS NOT DISTINCT FROM f.uidvalidity
                            AND i.reason=coalesce(f.continuity_reason,'missing_reception'))<>1
                      OR NOT (
                          (f.continuity_state='held' AND f.continuity_reason='missing_cursor'
                              AND f.revision=0 AND f.uidvalidity IS NULL AND f.observed_uidvalidity IS NULL
                              AND f.writer_id IS NULL AND EXISTS (
                                  SELECT 1 FROM email_accounts a WHERE a.id=f.account_id)
                              AND NOT EXISTS (SELECT 1 FROM mailbox_sync_state s WHERE s.account_id=f.account_id))
                          OR (f.continuity_state='verified' AND f.continuity_reason IS NULL AND EXISTS (
                              SELECT 1 FROM mailbox_sync_state s
                              JOIN tasks t ON t.id=s.task_id AND t.email_account_id=s.account_id
                              JOIN reminder_delivery_grants g ON g.task_id=t.id AND g.action='email_read_notify'
                              WHERE (s.account_id,s.mailbox,s.uidvalidity,s.scanned_through,s.revision)=
                                    (f.account_id,f.folder,f.uidvalidity,f.scanned_through,f.revision)
                                AND f.observed_uidvalidity IS NOT DISTINCT FROM s.observed_uidvalidity
                                AND f.reset_uidvalidity IS NOT DISTINCT FROM s.reset_uidvalidity
                                AND ((t.state='paused' AND f.writer_id IS NULL)
                                  OR (t.state='enabled' AND f.writer_type='monitor' AND f.writer_id=t.id
                                      AND f.authorization_generation=g.account_generation))))
                      ) IS TRUE
               )
               OR EXISTS (SELECT 1 FROM ai_allowance_days)
               OR EXISTS (SELECT 1 FROM ai_allowance_policies)
               OR EXISTS (SELECT 1 FROM email_classifications WHERE task_id IS NULL OR batch_id IS NULL)
               OR EXISTS (SELECT 1 FROM email_reply_operations WHERE task_id IS NULL OR receipt_key IS NULL)
            THEN RAISE EXCEPTION 'refusing lossy downgrade of workflow or mailbox evidence'; END IF;
        END $$;
        DO $$
        BEGIN
            IF current_schema()='public' AND to_regrole('eshopi_bot') IS NOT NULL AND to_regrole('eshopi_worker') IS NOT NULL THEN
                REVOKE SELECT ON public.alembic_version FROM eshopi_bot, eshopi_worker;
                REVOKE INSERT ON public.email_reply_operations FROM eshopi_worker;
                GRANT UPDATE ON public.email_classifications TO eshopi_worker;
                GRANT UPDATE ON public.result_notifications TO eshopi_bot;
            END IF;
        END $$;
        DROP TRIGGER verify_batch_member ON email_processing_items;
        DROP FUNCTION verify_batch_member();
        DROP TRIGGER verify_allowance_notice ON result_notifications;
        DROP FUNCTION verify_allowance_notice();
        DROP FUNCTION retire_paused_binding(uuid,uuid,bigint,bigint,bigint);
        DROP FUNCTION lock_allowance_policy(bigint,bigint,bigint,text);
        DROP TRIGGER preserve_revocation ON email_mailbox_grants;
        DROP FUNCTION preserve_revocation();
        DROP TRIGGER protect_first_exhaustion ON ai_allowance_days;
        DROP FUNCTION protect_first_exhaustion();
        DROP FUNCTION lock_mailbox_grant(uuid,bigint,bigint,bigint,uuid,bigint,text);
        DROP TRIGGER legacy_source ON email_reply_operations;
        DROP TRIGGER legacy_source ON email_reply_message_refs;
        DROP TRIGGER legacy_source ON email_reply_drafts;
        DROP TRIGGER legacy_source ON email_classifications;
        DROP FUNCTION legacy_message_source();
        DROP TABLE email_ai_attempts;
        DROP TABLE email_notice_items;
        ALTER TABLE workflow_schedule_bindings DROP CONSTRAINT fk_binding_approval;
        DROP INDEX uq_workflow_schedule_definition;
        ALTER TABLE workflow_schedule_bindings ADD CONSTRAINT uq_workflow_schedule_definition UNIQUE(definition_id);
        ALTER TABLE workflow_step_attempts DROP CONSTRAINT ck_workflow_attempt_outcome;
        ALTER TABLE workflow_step_attempts ADD CONSTRAINT ck_workflow_attempt_outcome CHECK
            (outcome IN ('in_progress','succeeded','temporary_failure','permanent_failure','blocked','abandoned','uncertain'));
        ALTER TABLE result_notifications DROP CONSTRAINT ck_result_notification_source;
        ALTER TABLE result_notifications ADD CONSTRAINT ck_result_notification_source CHECK
            (source_kind IN ('reply_operation','reply_delivery','recovery_ongoing','recovery_success') AND locale IN ('en','pl'));
        ALTER TABLE email_classifications DROP CONSTRAINT email_classifications_pkey;
        ALTER TABLE email_classifications DROP CONSTRAINT uq_legacy_classification;
        ALTER TABLE email_classifications ADD PRIMARY KEY(task_id,account_id,uidvalidity,uid);
        ALTER TABLE email_classifications ALTER COLUMN batch_id SET NOT NULL;
        ALTER TABLE email_reply_operations ALTER COLUMN receipt_key SET NOT NULL;
        ALTER TABLE email_reply_operations ALTER COLUMN task_id SET NOT NULL, ALTER COLUMN monitor_grant_id SET NOT NULL;
        ALTER TABLE email_reply_message_refs ALTER COLUMN task_id SET NOT NULL, ALTER COLUMN monitor_grant_id SET NOT NULL;
        ALTER TABLE email_reply_drafts ALTER COLUMN task_id SET NOT NULL, ALTER COLUMN monitor_grant_id SET NOT NULL;
    """)
    connection.exec_driver_sql("""
        ALTER TABLE mutation_receipts DROP COLUMN actor_id;
        ALTER TABLE mutation_receipts DROP COLUMN chat_id;
        ALTER TABLE mutation_receipts DROP COLUMN bot_id;
        ALTER TABLE mutation_receipts DROP COLUMN operation;
        ALTER TABLE mutation_receipts DROP COLUMN task_id;
        ALTER TABLE mutation_receipts DROP COLUMN original_generation;
        ALTER TABLE mutation_receipts DROP COLUMN resulting_generation;
        ALTER TABLE mutation_receipts DROP COLUMN outcome;
        ALTER TABLE mutation_receipts DROP COLUMN preview_fingerprint;
        ALTER TABLE workflow_schedule_bindings DROP COLUMN singleton;
        ALTER TABLE workflow_runs DROP COLUMN effective_parameters;
        ALTER TABLE workflow_runs DROP COLUMN approved_targets;
        ALTER TABLE workflow_runs DROP COLUMN trigger_instant;
        ALTER TABLE workflow_runs DROP COLUMN reporting_windows;
        ALTER TABLE workflow_step_runs DROP COLUMN processing_counts;
        ALTER TABLE email_classifications DROP COLUMN result_id;
        ALTER TABLE email_classifications DROP COLUMN source_id;
        ALTER TABLE email_classifications DROP COLUMN processing_batch_id;
        ALTER TABLE email_classifications DROP COLUMN canonical;
        ALTER TABLE email_reply_operations DROP COLUMN source_id;
        ALTER TABLE email_reply_operations DROP COLUMN mailbox_grant_id;
        ALTER TABLE email_reply_operations DROP COLUMN batch_id;
        ALTER TABLE email_reply_message_refs DROP COLUMN source_id;
        ALTER TABLE email_reply_message_refs DROP COLUMN mailbox_grant_id;
        ALTER TABLE email_reply_drafts DROP COLUMN source_id;
        ALTER TABLE email_reply_drafts DROP COLUMN mailbox_grant_id;
        DROP TABLE ai_allowance_days;
        DROP TABLE ai_allowance_policy_changes;
        DROP TABLE ai_allowance_policies;
        DROP TABLE email_case_events;
        DROP TABLE email_processing_items;
        DROP TABLE email_processing_batches;
        DROP TABLE email_coverage_intervals;
        DROP TABLE email_message_sources;
        DROP TABLE mailbox_folder_sync;
        DROP TABLE email_mailbox_grants;
        DROP TABLE workflow_schedule_approvals;
    """)
