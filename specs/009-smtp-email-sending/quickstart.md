# Validation quickstart: SMTP Email Sending

The [verification record](#verification-record) lists operator-reported and database-verified smoke results.

## Setup

Prepare two disposable mail accounts and explicit test recipients. Use a private test bot
and the existing protected operator and worker settings. Test against the isolated
`eshopi_e2e` database and use `eshopi_test` for the PostgreSQL suite. Keep the existing
smoke databases and launch profiles separate. [E2E environment](../../docs/e2e-test-plan.md)

In the migration-admin terminal with the isolated migration URL already supplied:

```powershell
uv sync --locked
uv run --locked --no-env-file alembic upgrade head
uv run --locked --no-env-file alembic current
```

Apply or reapply the credential-store grants as described in the existing E2E setup.
In the protected Credential Operator terminal, use the actual tested provider hostnames.
The reserved examples below stand for those endpoints.

```powershell
uv run --locked --no-env-file python -m eshopi_agent.worker.email_accounts configure-smtp shop --host smtp.shop.example.test --port 465 --tls implicit-tls --from-address shop@example.test --credential-mode shared
uv run --locked --no-env-file python -m eshopi_agent.worker.email_accounts configure-smtp support --host smtp.support.example.test --port 587 --tls starttls --from-address support@example.test --credential-mode separate
uv run --locked --no-env-file python -m eshopi_agent.worker.email_accounts verify-smtp shop
uv run --locked --no-env-file python -m eshopi_agent.worker.email_accounts verify-smtp support
```

Expect a safe verified result with zero emails sent during setup. Before testing
submission, check the operator replacement paths with disposable provider credentials:

```powershell
uv run --locked --no-env-file python -m eshopi_agent.worker.email_accounts replace-password shop
uv run --locked --no-env-file python -m eshopi_agent.worker.email_accounts replace-shared-password shop
uv run --locked --no-env-file python -m eshopi_agent.worker.email_accounts replace-smtp-password support
```

The first command directs the operator to `replace-shared-password` and exits without
asking for credentials. Provide a disposable invalid candidate to the shared command
and verify the stored profiles and revisions stay intact. Then provide a candidate
valid at both endpoints. Expect both credential revisions and the SMTP profile revision
to advance in one operation. For the separate account, expect only the SMTP revision
and SMTP profile revision to advance. Check both IMAP monitors keep their progress.

In independent role-scoped shells targeting `eshopi_e2e`, start the existing
processes. Load the protected E2E Fernet key in the **worker's** shell and run
the preflight there before starting the worker. Use
[the E2E worker setup](../../docs/e2e-test-plan.md#7-start-the-worker-and-verify-the-scheduler)
for the role-scoped settings.

```powershell
# Bot
uv run --locked --no-env-file python -m eshopi_agent.bot
# Worker
uv run --locked --no-env-file python -I -B scripts/validate-launch.py worker
if ($LASTEXITCODE -ne 0) { throw 'Worker preflight failed.' }
uv run --locked --no-env-file python -m eshopi_agent.worker
```

## Acceptance walkthrough

1. Send the [example request](contracts/smtp-email-sending.md#telegram-tools) with a real
   disposable recipient. Compare the preview against the original. Before confirming,
   verify that no email arrives. Confirm by direct reply. Record the returned job UUID.
2. With the worker stopped, ask `Check email delivery status for <job UUID>`. Expect
   Queued, no confirmation request, and no new mutation receipt. Try the lookup from a
   second account and verify the configured private-user boundary. Check an arbitrary
   UUID from the authorized chat and expect the generic not-found response.
3. Start the worker. Compare the observed email against the approved envelope, subject,
   and body. Ask the same status question and expect Accepted by SMTP server. Query safe
   metadata below and verify payload cleanup. Repeat for the other TLS and credential mode.
4. Confirm a fresh job, then disable or replace its SMTP configuration while the worker is
   stopped. Restart and verify the old job is revoked and no message arrives. Verify the
   account's existing IMAP monitoring works after the SMTP changes.
5. Exercise two concurrent claims, a rejected recipient, a crash before DATA permit, and
   a lost final response with the deterministic tests in `tests/test_outbound_email_worker.py` and `tests/test_smtp_submission.py`. Verify the status for the
   uncertain result reads Uncertain — review required, and no subsequent SMTP submission
   attempt occurred. Record operator-observed outcomes separately from fixture results.

Use only sanitized metadata in the administrative PostgreSQL session:

```sql
SELECT id, state, safe_reason, created_at, updated_at, settled_at
FROM outbound_email_jobs
ORDER BY created_at DESC LIMIT 10;

SELECT job_id, attempt_number, phase, safe_reason, started_at, finished_at,
       data_permitted_at IS NOT NULL AS data_permitted
FROM outbound_email_attempts
ORDER BY started_at DESC LIMIT 10;
```

Verify payload deletion through an operator-approved aggregate check in the disposable
administrator session. Do not select message fields:

```sql
SELECT j.id, j.state, p.job_id IS NOT NULL AS payload_present
FROM outbound_email_jobs j
LEFT JOIN outbound_email_payloads p ON p.job_id = j.id
ORDER BY j.created_at DESC LIMIT 10;
```

Run the [complete locked QA harness](../../README.md#development-setup) and
[PostgreSQL integration suite](../../README.md#run-postgresql-integration-tests).
Record live smoke and automation outcomes separately.

## Verification record

The locked automated harness passed 223 default tests and 45 PostgreSQL tests.
Ruff lint and formatting, mypy, and the pinned dependency and Python checks passed.

| Check | Evidence |
|---|---|
| Shared replacement and separate rotation | PostgreSQL fixtures exercise dual-endpoint verification, failure before save, rollback after the first write, stale revisions, and independent protocol rotation. |
| Telegram review and job lookup | Fixture tests cover body isolation, literal fields, tamper and expiry checks, replay, scoped results, and read-only status without a model call. |
| SMTP transport and job recovery | Fixture tests cover mandatory TLS, rejected recipients, MIME fidelity, child timeout and cancellation, final-response handling, fenced recovery, bounded expiry and cleanup. |
### Manual E2E results

Evidence from December 17, 2026 UTC comes from the operator report for SMTP
verification and read-only PostgreSQL checks in `eshopi_e2e` for persisted outcomes.
The database checks selected status, attempt counts, permit presence and payload
presence. Provider inboxes and Telegram message content were outside those checks.

| Check | Result | Evidence |
|---|---|---|
| Authentication-only `verify-smtp` for both accounts | Passed, operator-reported | The operator confirmed both accounts passed. The active profiles use implicit TLS with shared credentials for `shop` and STARTTLS with separate credentials for `support-corrected`. |
| Submission through both configured accounts | Passed for server acceptance | PostgreSQL recorded four accepted `shop` jobs and one accepted `support-corrected` job. Each had one attempt and one durable DATA permit. |
| Revoke a queued `shop` send and restore SMTP | Passed for the saved outcome | The revoked job settled with `authorization_changed`, zero DATA permits and no retained payload. The profile was enabled when inspected, and two later `shop` jobs reached SMTP acceptance. |
| Terminal payload cleanup | Passed | All eight inspected terminal jobs had no live payload. |
| Initial worker credential setup | Failed during setup and diagnosed | With the E2E Fernet key missing from the worker process, one job per account failed with `connection_failed` and zero DATA permits. The saved E2E key matched the database verifier. Later submissions on both accounts reached acceptance. |
| IMAP activity after the SMTP changes | Confirmed cursor progress | The `shop` and `support-corrected` monitor cursors advanced later in the E2E run. |
| Exact preview and inbox receipt, no pre-confirmation mail, live Telegram status and cross-scope denial | Pending | Requires direct observation of the Telegram chat and recipient inbox. |
| Live credential replacement and negative authentication or TLS checks | Pending | Requires an operator run observing both endpoint checks and the credential revisions before and after the operation. Current revisions alone cannot prove the replacement walkthrough. |
| Live provider interruption and duplicate-send checks | Pending | Deterministic fixtures cover recipient refusal, claim races, and loss of the final response. |

### Follow-up backlog

| Item | Observed limitation and follow-up scope |
|---|---|
| Worker configuration and preflight | Direct Windows launches inherit settings from their own shell. A successful operator verification does not validate the worker's key. Extend startup and launcher preflight with role-scoped SMTP schema and grant checks and safe, actionable diagnostics for missing or mismatched Fernet keys. Validate classifier enablement, its dedicated key and model together, since a standalone Responses API call can succeed while the worker has no classifier and holds classified monitors as `classification_unavailable`. |
| SMTP error categories and Windows child diagnostics | Worker credential and payload-validation failures currently share `connection_failed` with transport errors. Expose sanitized stages for configuration, credential binding, payload validation, child launch or IPC, and SMTP protocol failures. Preserve the one-shot DATA boundary and the current no-replay rule for uncertain submissions. |
| IMAP protocol diagnosis and recovery | An `email_protocol` failure holds the delivery grant and clears the next run. The saved categorical reason cannot distinguish a rejected mailbox command, an unexpected UID response or a reader subprocess failure. Add safe stage-specific diagnostics and a recovery check that preserves the saved cursor. |
| IMAP Sent folder synchronization | SMTP acceptance has no corresponding IMAP Sent synchronization in Feature 009. Specify provider-managed Sent copies and app-managed copies, folder discovery, credentials and authorization, and deduplication and recovery if a Sent copy fails after SMTP acceptance. Sent synchronization must never trigger SMTP resubmission. |
