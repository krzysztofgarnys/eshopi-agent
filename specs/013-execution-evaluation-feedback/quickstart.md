# Verification Quickstart — Execution Evaluation & Feedback

## Automated QA

Run the [locked README harness](../../README.md#development-setup) and
[PostgreSQL integration suite](../../README.md#run-postgresql-integration-tests)
against a fresh disposable database. Apply migration and role grants in the
integration fixtures. Verify legacy nulls, bounded durations, recorded versus
missing model identity, classification backoff and uncertainty, role denials,
and rating races across repeated updates and restarts.

Exercise all feedback actions and test wrong actor, chat, bot, source grant,
draft revision, and expired prompt. Assert that text is rejected safely and
purged at every draft payload lifecycle boundary while structured evidence
survives. Verify legacy draft flows and SMTP safeguards with the existing suites.

## Minimal live E2E

1. Use the existing isolated E2E database, synthetic mailbox and authorized
   private Telegram chat described in the [E2E test plan](../../docs/e2e-test-plan.md).
   Apply the migration with `uv run --locked --no-env-file alembic upgrade head`
   in the E2E administrator shell and apply the existing role-grants script.
2. Record a start time with `SELECT now() AS feature013_started \gset` in the
   E2E administrator psql session. Keep that session open. Start the Bot and
   Worker with the saved E2E profiles. Use an already authorized mailbox with
   classification, AI reply drafting, and conversational replies enabled.

   ```powershell
   .\scripts\setup-env.ps1 -Role Bot -Environment E2E -Start
   .\scripts\setup-env.ps1 -Role Worker -Environment E2E -Start
   ```

3. Generate synthetic draft results with **Show me recent email** and
   **Reply to the first email**. Use **Helpful** on one result. On separate
   revisions or drafts, use **Not helpful** and choose a reason, **Comment**,
   or **Submit without detail**. Reply directly to the comment prompt with
   synthetic feedback. Redisplay a rated revision after a Bot restart and tap
   again. Expect one durable rating per revision. Open a comment prompt, revise
   the draft, then reply to the old prompt. Expect a safe unavailable message.
4. Open Revise without submitting instructions, then accept an AI revision.
   Discard another draft through its confirmation and open, then confirm, a send
   preview for a synthetic recipient. Record the three signals against the
   acted-on revisions. Verify that the prompts and unconfirmed preview added
   no signal and the confirmed send queued once.
5. Inspect the records in the same psql session. A measured model call can show
   a model and duration. A run without a measured call can leave them blank.
   Expect one row per rating, and a comment presence flag that clears after
   the rated draft revision is replaced or its content is removed. Use only a
   synthetic recipient for the confirmed send case.

```sql
BEGIN READ ONLY;
SELECT uid, status, reason, attempt_count, model_id, model_duration_ms
FROM public.email_classifications
WHERE finished_at >= :'feature013_started'::timestamptz;

SELECT id, kind, state, safe_reason, model_id, model_duration_ms
FROM public.email_reply_operations
WHERE kind IN ('draft', 'regenerate')
  AND created_at >= :'feature013_started'::timestamptz;

SELECT draft_id, draft_revision, rating, reason, comment IS NOT NULL AS has_comment
FROM public.email_draft_feedback
WHERE created_at >= :'feature013_started'::timestamptz;

SELECT 'revise' AS signal, id AS action_id, draft_id, draft_revision
FROM public.email_reply_operations
WHERE kind = 'regenerate' AND draft_id IS NOT NULL
  AND created_at >= :'feature013_started'::timestamptz
UNION ALL
SELECT 'discard', id, id, revision FROM public.email_reply_drafts
WHERE state = 'discarded' AND updated_at >= :'feature013_started'::timestamptz
UNION ALL
SELECT 'confirmed_send', j.id, d.id, d.revision
FROM public.outbound_email_jobs j
JOIN public.email_reply_drafts d ON d.id = j.reply_draft_id
WHERE j.created_at >= :'feature013_started'::timestamptz;
COMMIT;
```

## Verification Record

The locked QA harness passed with uv 0.13.15 and Python 3.13.18. Dependency
lock and sync, Ruff lint and formatting, and mypy passed. The full suites
passed 279 default tests and 63 PostgreSQL tests against a disposable
PostgreSQL 18 database. Both suites emitted existing Telegram dependency
deprecation warnings for `retry_after`.

The PostgreSQL regressions verified the additive migration and restricted
roles, classification and draft observations, scoped rating replays,
comment cleanup, and the existing draft and confirmed-send safeguards.
The redacted secret-pattern scan found only existing CI and test fixtures.

Live Telegram, mailbox, and confirmed-send verification remains pending E2E.
