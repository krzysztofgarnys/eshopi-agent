-- Apply as a PostgreSQL administrator after migration 0004_credential_store.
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

COMMIT;
