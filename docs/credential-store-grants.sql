-- Apply as a PostgreSQL administrator after the applicable migration. Reapply after 0007_smtp_email_sending.
-- Create the four dedicated roles in the quickstart before applying this file.
-- This example targets the public application schema. Use the same schema consistently.
BEGIN;

GRANT USAGE ON SCHEMA public TO eshopi_bot, eshopi_worker, eshopi_credential_operator, eshopi_account_lock;
REVOKE ALL ON public.email_accounts, public.credential_records, public.credential_key_checks
    FROM PUBLIC, eshopi_bot, eshopi_worker, eshopi_credential_operator, eshopi_account_lock;

GRANT SELECT, INSERT ON public.mutation_receipts TO eshopi_bot;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.tasks, public.reminder_delivery_grants TO eshopi_bot;
GRANT SELECT, UPDATE ON public.scheduled_occurrences, public.mail_notification_batches, public.mailbox_sync_state
    TO eshopi_bot;
GRANT SELECT ON public.missed_occurrence_summaries TO eshopi_bot;
GRANT INSERT ON public.missed_occurrence_summaries TO eshopi_bot;
GRANT SELECT (id, alias, host, port, enabled, authorization_generation) ON public.email_accounts TO eshopi_bot;

GRANT SELECT, INSERT, UPDATE ON public.tasks, public.reminder_delivery_grants,
    public.scheduled_occurrences, public.execution_attempts, public.missed_occurrence_summaries,
    public.mail_notification_batches, public.mailbox_sync_state TO eshopi_worker;
GRANT SELECT ON public.email_accounts, public.credential_records, public.credential_key_checks TO eshopi_worker;
-- PostgreSQL requires an UPDATE column privilege for SELECT FOR UPDATE.
GRANT UPDATE (id) ON public.email_accounts TO eshopi_account_lock;
GRANT SELECT (id, alias, enabled, authorization_generation) ON public.email_accounts TO eshopi_account_lock;

GRANT SELECT, INSERT ON public.email_accounts, public.credential_records, public.credential_key_checks
    TO eshopi_credential_operator;
GRANT UPDATE (enabled, authorization_generation) ON public.email_accounts TO eshopi_credential_operator;
GRANT UPDATE (ciphertext, envelope_version, revision) ON public.credential_records TO eshopi_credential_operator;

-- A new function owner needs CREATE on its schema during transfer.
GRANT CREATE ON SCHEMA public TO eshopi_account_lock;
ALTER FUNCTION public.lock_email_account(uuid) OWNER TO eshopi_account_lock;
REVOKE CREATE ON SCHEMA public FROM eshopi_account_lock;
ALTER FUNCTION public.lock_email_account(uuid) SECURITY DEFINER;
REVOKE ALL ON FUNCTION public.lock_email_account(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.lock_email_account(uuid) TO eshopi_bot, eshopi_worker;

DO $$ BEGIN
    IF to_regclass('public.email_classifications') IS NOT NULL THEN
        REVOKE ALL ON public.email_classifications FROM PUBLIC, eshopi_bot, eshopi_credential_operator;
        GRANT SELECT, INSERT, UPDATE ON public.email_classifications TO eshopi_worker;
    END IF;
END $$;

DO $$ BEGIN
    IF to_regclass('public.email_smtp_profiles') IS NOT NULL THEN
        REVOKE ALL ON public.email_smtp_profiles, public.outbound_email_jobs,
            public.outbound_email_payloads, public.outbound_email_attempts
            FROM PUBLIC, eshopi_bot, eshopi_worker, eshopi_credential_operator;
        GRANT SELECT (account_id, from_address, enabled, revision, credential_revision)
            ON public.email_smtp_profiles TO eshopi_bot;
        GRANT SELECT (id, receipt_key, actor_id, chat_id, bot_id, state, safe_reason,
            created_at, updated_at, settled_at) ON public.outbound_email_jobs TO eshopi_bot;
        GRANT INSERT (id, receipt_key, actor_id, chat_id, bot_id, account_id,
            account_generation, profile_revision, credential_revision, state, created_at,
            eligible_until, updated_at) ON public.outbound_email_jobs TO eshopi_bot;
        GRANT INSERT (job_id, from_address, recipients, subject, body)
            ON public.outbound_email_payloads TO eshopi_bot;
        GRANT SELECT ON public.email_smtp_profiles TO eshopi_worker;
        GRANT SELECT, DELETE ON public.outbound_email_payloads TO eshopi_worker;
        GRANT SELECT ON public.outbound_email_jobs TO eshopi_worker;
        GRANT UPDATE (state, safe_reason, updated_at, settled_at, claim_token, lease_until)
            ON public.outbound_email_jobs TO eshopi_worker;
        GRANT SELECT, INSERT, UPDATE ON public.outbound_email_attempts TO eshopi_worker;
        GRANT SELECT, INSERT, UPDATE ON public.email_smtp_profiles TO eshopi_credential_operator;
    END IF;
END $$;

DO $$ BEGIN
    IF to_regclass('public.email_reply_ai_grants') IS NOT NULL THEN
        REVOKE ALL ON public.email_reply_ai_grants, public.email_reply_operations,
            public.email_reply_operation_inputs, public.email_reply_message_refs,
            public.email_reply_drafts, public.email_reply_draft_payloads
            FROM PUBLIC, eshopi_bot, eshopi_worker, eshopi_credential_operator;
        GRANT SELECT, INSERT ON public.email_reply_ai_grants TO eshopi_bot;
        GRANT UPDATE (revoked_at) ON public.email_reply_ai_grants TO eshopi_bot;
        GRANT SELECT ON public.email_reply_ai_grants TO eshopi_worker;
        GRANT SELECT, INSERT ON public.email_reply_operations TO eshopi_bot;
        GRANT INSERT ON public.email_reply_operation_inputs TO eshopi_bot;
        GRANT SELECT ON public.email_reply_message_refs TO eshopi_bot;
        GRANT SELECT ON public.email_reply_drafts TO eshopi_bot;
        GRANT UPDATE (revision, state, updated_at, expires_at) ON public.email_reply_drafts TO eshopi_bot;
        GRANT SELECT, DELETE ON public.email_reply_draft_payloads TO eshopi_bot;
        GRANT UPDATE (body) ON public.email_reply_draft_payloads TO eshopi_bot;
        GRANT SELECT ON public.email_reply_operations TO eshopi_worker;
        GRANT UPDATE (state, safe_reason, settled_at, claim_token, lease_until, model_dispatched_at, draft_id)
            ON public.email_reply_operations TO eshopi_worker;
        GRANT SELECT, DELETE ON public.email_reply_operation_inputs TO eshopi_worker;
        GRANT SELECT, INSERT, DELETE ON public.email_reply_message_refs TO eshopi_worker;
        GRANT SELECT, INSERT ON public.email_reply_drafts TO eshopi_worker;
        GRANT UPDATE (revision, state, safe_reason, updated_at, expires_at) ON public.email_reply_drafts TO eshopi_worker;
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.email_reply_draft_payloads TO eshopi_worker;
        GRANT SELECT (reply_draft_id), INSERT (reply_draft_id) ON public.outbound_email_jobs TO eshopi_bot;
        GRANT INSERT (in_reply_to, "references") ON public.outbound_email_payloads TO eshopi_bot;
    END IF;
END $$;

DO $$ BEGIN
    IF to_regclass('public.result_notifications') IS NOT NULL THEN
        REVOKE ALL ON public.conversation_contexts, public.conversation_views,
            public.result_notifications
            FROM PUBLIC, eshopi_bot, eshopi_worker, eshopi_credential_operator;
        GRANT SELECT, INSERT, UPDATE, DELETE ON public.conversation_contexts, public.conversation_views TO eshopi_bot;
        GRANT SELECT, INSERT, UPDATE ON public.result_notifications TO eshopi_bot;
        GRANT UPDATE (result_draft_revision) ON public.email_reply_operations TO eshopi_worker;
        GRANT UPDATE (courtesy_spans) ON public.email_reply_draft_payloads TO eshopi_bot;
    END IF;
END $$;

DO $$ BEGIN
    IF to_regclass('public.email_recovery_episodes') IS NOT NULL THEN
        REVOKE ALL ON public.email_recovery_episodes
            FROM PUBLIC, eshopi_bot, eshopi_worker, eshopi_credential_operator;
        GRANT SELECT, INSERT, UPDATE ON public.email_recovery_episodes TO eshopi_worker;
        GRANT SELECT ON public.email_recovery_episodes TO eshopi_bot;
        GRANT INSERT (id, source_kind, source_id, actor_id, bot_id, chat_id, locale, state, created_at)
            ON public.result_notifications TO eshopi_worker;
    END IF;
END $$;

DO $$ BEGIN
    IF to_regclass('public.email_draft_feedback') IS NOT NULL THEN
        REVOKE ALL ON public.email_draft_feedback
            FROM PUBLIC, eshopi_bot, eshopi_worker, eshopi_credential_operator;
        GRANT INSERT ON public.email_draft_feedback TO eshopi_bot;
        GRANT SELECT (draft_id, draft_revision), UPDATE (comment)
            ON public.email_draft_feedback TO eshopi_bot, eshopi_worker;
        GRANT UPDATE (model_id, model_duration_ms)
            ON public.email_reply_operations TO eshopi_worker;
    END IF;
END $$;

DO $$ BEGIN
    IF to_regclass('public.email_prompt_versions') IS NOT NULL THEN
        REVOKE ALL ON public.email_prompt_versions, public.email_prompt_active,
            public.email_prompt_evaluation_runs, public.email_prompt_activations
            FROM PUBLIC, eshopi_bot, eshopi_worker, eshopi_credential_operator;
        GRANT SELECT ON public.email_prompt_versions, public.email_prompt_active TO eshopi_worker;
        GRANT UPDATE (prompt_version_id) ON public.email_reply_operations TO eshopi_worker;
    END IF;
END $$;

DO $$ BEGIN
    IF to_regclass('public.capability_gap_observations') IS NOT NULL THEN
        REVOKE ALL ON public.capability_gap_observations
            FROM PUBLIC, eshopi_bot, eshopi_worker, eshopi_credential_operator, eshopi_account_lock;
        GRANT SELECT, INSERT ON public.capability_gap_observations TO eshopi_bot;
    END IF;
END $$;

DO $$ BEGIN
    IF to_regclass('public.capability_gap_categories') IS NOT NULL THEN
        REVOKE ALL ON public.capability_gap_categories
            FROM PUBLIC, eshopi_bot, eshopi_worker, eshopi_credential_operator, eshopi_account_lock;
        GRANT SELECT, INSERT (actor_id, chat_id, bot_id, capability_id)
            ON public.capability_gap_categories TO eshopi_bot;
    END IF;
END $$;

DO $$ BEGIN
    IF to_regclass('public.workflow_definitions') IS NOT NULL THEN
        REVOKE ALL ON public.workflow_definitions, public.workflow_definition_revisions, public.workflow_schedule_bindings, public.workflow_runs, public.workflow_step_runs, public.workflow_step_attempts
            FROM PUBLIC, eshopi_bot, eshopi_worker, eshopi_credential_operator, eshopi_account_lock;
        GRANT SELECT ON
            public.workflow_definitions, public.workflow_definition_revisions, public.workflow_schedule_bindings,
            public.workflow_runs TO eshopi_bot;
        GRANT SELECT (run_id, position, step_id, skill_id, contract_version, status,
            attempt_count, safe_reason, created_at, started_at, updated_at, finished_at)
            ON public.workflow_step_runs TO eshopi_bot;
        GRANT SELECT (run_id, position, number, started_at, finished_at, outcome)
            ON public.workflow_step_attempts TO eshopi_bot;
        GRANT INSERT ON public.workflow_schedule_bindings, public.workflow_step_runs TO eshopi_bot;
        GRANT INSERT (id, actor_id, chat_id, bot_id, definition_id, revision_id, trigger_kind,
            manual_delivery_key, approved_actions, status, created_at, updated_at) ON public.workflow_runs TO eshopi_bot;
        GRANT UPDATE (revision_id, grant_id, approved_actions) ON public.workflow_schedule_bindings TO eshopi_bot;
        GRANT SELECT ON public.workflow_definitions, public.workflow_definition_revisions,
            public.workflow_schedule_bindings, public.workflow_runs, public.workflow_step_runs, public.workflow_step_attempts TO eshopi_worker;
        GRANT INSERT ON public.workflow_step_runs, public.workflow_step_attempts TO eshopi_worker;
        GRANT INSERT (id, actor_id, chat_id, bot_id, definition_id, revision_id, trigger_kind,
            occurrence_id, schedule_task_id, grant_id, approved_actions, status, created_at, updated_at)
            ON public.workflow_runs TO eshopi_worker;
        GRANT UPDATE (status, started_at, updated_at, finished_at, safe_reason) ON public.workflow_runs TO eshopi_worker;
        GRANT UPDATE (status, ready_at, claim_token, claim_until, reconcile_until, attempt_count,
            output, safe_reason, started_at, updated_at, finished_at) ON public.workflow_step_runs TO eshopi_worker;
        GRANT UPDATE (intent_at, finished_at, outcome, provider_reference) ON public.workflow_step_attempts TO eshopi_worker;
    END IF;
END $$;

DO $$ BEGIN
    IF to_regclass('public.mailbox_folder_sync') IS NOT NULL THEN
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
    END IF;
END $$;
COMMIT;
