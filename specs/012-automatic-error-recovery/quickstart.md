# Verification Quickstart — Automatic Error Recovery and Retry

## Automated QA

Run the [locked QA harness and PostgreSQL suite](../../README.md#development-setup). Use the disposable test database from the repo instructions. The task list names the new regression files and the existing verification suites to extend. The test clock and fault fixtures should exercise the cap, jitter, provider minimum, restarts and stale claims without real waiting or external calls.

## Minimal live E2E

1. Use the existing isolated E2E setup, following the [administrator and profile procedure](../../docs/e2e-test-plan.md) and [launcher instructions](../011-conversational-result-delivery/existing-e2e-smoke.md). Apply the migration with `uv run --locked --no-env-file alembic upgrade head` in the E2E administrator shell, then apply the repository grants using the runbook. Leave existing accounts and secrets intact.
2. Start the updated Bot and Worker through `scripts/setup-env.ps1` using the saved `-Role Bot -Environment E2E` and `-Role Worker -Environment E2E` profiles. In the authorized Telegram chat run `List my tasks` and identify two active test monitors. Record their cursors and next due times using a read-only administrator session.
3. Induce a controlled temporary connection failure for one disposable IMAP fixture. Keep the other mailbox reachable. Let the first failure commit, record the retry time, and restart only the E2E Worker before that due time. Verify the saved due time survives, the other mailbox continues, and one ongoing notice arrives after the third failure.
4. Restore the fixture, send a synthetic email and wait for the next eligible retry. Verify one recovery notice, one new-mail count, monotonic cursor progress and a future normal check. Confirm the configured schedule and authorization stayed in place.
5. If an isolated classifier fixture is available, return a documented temporary non-acceptance and then a valid response. Verify count-only mail delivery can continue, classifier state returns to normal and no count is duplicated. Use automated integration coverage for this scenario if safe live fault injection is unavailable and mark live evidence pending.
6. On a disposable test task, pause it from Telegram while a retry waits using the existing task controls. Verify no retry or stale notice after the saved due time; explicitly resume only that test task if restoring its original state. Restore the injected fault and any local E2E processes or temporary fixtures used in the test.

Run the launch commands in separate PowerShell terminals after the migration and grants.

```powershell
& .\scripts\setup-env.ps1 -Role Bot -Environment E2E -Start
```

```powershell
& .\scripts\setup-env.ps1 -Role Worker -Environment E2E -Start
```

In the E2E administrator psql terminal, substitute the ID shown for the disposable
monitor by `List my tasks`. Run each verification in a fresh read-only transaction.

```sql
\set task_id '00000000-0000-0000-0000-000000000000'
BEGIN READ ONLY;
SELECT version_num FROM public.alembic_version;
SELECT t.state, t.next_due_at, m.uidvalidity, m.scanned_through
FROM public.tasks t
LEFT JOIN public.mailbox_sync_state m ON m.task_id = t.id
WHERE t.id = :'task_id'::uuid;
SELECT operation, state, safe_reason, failure_count, retry_count,
       first_failed_at, last_failed_at, next_retry_at, recovered_at
FROM public.email_recovery_episodes
WHERE task_id = :'task_id'::uuid ORDER BY first_failed_at;
SELECT n.source_kind, n.state, count(*)
FROM public.result_notifications n
JOIN public.email_recovery_episodes e ON e.id = n.source_id
WHERE e.task_id = :'task_id'::uuid
  AND n.source_kind IN ('recovery_ongoing', 'recovery_success')
GROUP BY e.id, n.source_kind, n.state;
COMMIT;
```

Expect migration `0010_email_recovery`. Use a fixture with controlled temporary
network unavailability. Keep credentials and mailbox namespace intact. If no such fixture
is available, leave the live outage scenario pending.

## Verification record

The pre-change baseline passed 271 default tests and 51 PostgreSQL tests.
The Feature 012 locked harness passed on 2026-12-19 with 274 default tests
and 61 PostgreSQL tests against a fresh disposable database. Dependency and
interpreter checks, Ruff lint and formatting, and mypy also passed. PostgreSQL
coverage includes the additive migration, a previously held monitor, restricted
role grants, restart and notice races, and the existing SMTP and reply workflows.

The finalization rerun on 2026-12-20 passed all 274 default tests and all 61
PostgreSQL tests using uv 0.13.15, Python 3.13.18 and a fresh disposable
PostgreSQL 18 database. The dependency lock, locked sync, Ruff lint and format,
and mypy checks passed. Both test suites emitted Telegram dependency deprecation
warnings for `retry_after`.

The classifier exception fix passed the full locked release harness on
2026-12-20 with 276 default tests and 62 PostgreSQL tests. The pinned
interpreter, dependency lock, locked sync, Ruff lint and format, and mypy
checks passed.

The [classification handler](../../src/eshopi_agent/worker/email_classification.py)
records `classification_unknown` when an unexpected classifier exception follows
submission intent. The [PostgreSQL regression](../../tests/test_email_classification_recovery.py)
verified that the same Worker delivered counts for both monitors, classified a
later message, and left the uncertain item at one attempt. The
[Worker shutdown tests](../../tests/test_scheduled_worker.py) verified in-flight
cancellation and graceful shutdown.

The final redacted secret-pattern scan covered the Feature 012 files and
tracked configuration examples. Matches were limited to disposable CI and
test credentials and a synthetic database URI. The working-tree and staged
diff whitespace checks passed.

### Live E2E evidence

The operator confirmed the live outcomes below in the isolated E2E environment.
The classifier batch and attempt counts were also checked in a read-only
PostgreSQL session.

| Live E2E check | Status | Observed outcome |
| --- | --- | --- |
| Automatic IMAP retry and recovery | Passed | The affected monitor retried and recovered automatically when IMAP access returned. |
| Recovery episode persistence | Passed | The IMAP recovery episode persisted across a Worker restart and its retry continued. |
| Independent mailbox monitoring | Passed | The other mailbox continued monitoring during the IMAP outage. |
| Telegram outage and recovery notices | Passed | The authorized chat received outage and recovery notifications, including the classifier recovery notice. |
| Classifier outage and independent count delivery | Passed | UID 252 exhausted its classification retries. Authorized new-mail counts continued to deliver during the outage. |
| Eligible classification recovery | Passed | UID 253 classified as `informational` and closed the classifier recovery episode. Its count had already been delivered. |
| Notification deduplication | Passed | No duplicates were observed. For UIDs 252, 253 and 254, each batch recorded one delivery attempt and exactly one execution attempt marked `delivered`. |
| Real provider after recovery | Passed | The operator confirmed a successful classification using the real provider after recovery. |
| Manual pause while a retry waits | Pending E2E | Automated pause coverage is separate from the live check. |

UID 254 remains an **unresolved interrupted classification attempt**. After
the classifier episode had recovered, UID 254 recorded one classification
attempt and settled as `classification_unknown` 30.6 seconds later, shortly
after a replacement Worker started. The timing is consistent with the
[claim-expiry handling for ambiguous model submissions](contracts/recovery.md#eligibility-and-timing).
The available evidence does not establish whether the fixture or application
caused the interruption. The notification batch delivered on its first attempt.
