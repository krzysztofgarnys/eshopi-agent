# Validation Quickstart: Email Integration

See the [live smoke test record](#live-smoke-test-record) for confirmed and pending
checks. Run the walkthrough with disposable accounts and record only observed results.

## Environment and automated checks

1. Use disposable PostgreSQL, two test IMAP inboxes with trusted TLS and supported
   credentials, and a test bot in the authorized private chat. Prepare separate
   protected environments for the bot and worker. Inject the IMAP secrets only
   into the worker and keep them out of terminal history.
2. Follow the [PostgreSQL and bot setup](../../README.md#start-postgresql-and-enable-task-management).
   Apply migrations and run the [complete QA sequence](../../README.md#development-setup)
   and [PostgreSQL suite](../../README.md#run-postgresql-integration-tests).

   ```powershell
   uv run --locked alembic upgrade head
   uv run --locked pytest
   uv run --locked pytest -m postgres
   ```

3. Provision two accounts using their actual trusted IMAP hostnames. The example
   domains below stand for those hosts. Enter each login at the prompt. Inject the
   passwords or app passwords in the worker terminal only as
   `ESHOPI_IMAP_SECRET_SHOP` and `ESHOPI_IMAP_SECRET_SUPPORT`. See the
   [protected setup contract](contracts/monitoring.md#protected-account-setup).

   ```powershell
   uv run --locked python -m eshopi_agent.worker.email_accounts provision shop --host imap.shop.example.test --credential-ref SHOP
   uv run --locked python -m eshopi_agent.worker.email_accounts provision support --host imap.support.example.test --credential-ref SUPPORT
   ```

## Live walkthrough

1. Add three existing messages to each test inbox and record their read flags.
   Start polling in its own terminal.

   ```powershell
   uv run --locked python -m eshopi_agent.bot
   ```

2. Ask the bot to monitor Shop every minute and Support every minute in separate
   requests. Verify each preview and reply directly with `/confirm`. Check the
   list for both monitors. Stop polling.
3. Start the worker with its own protected environment.

   ```powershell
   uv run --locked python -m eshopi_agent.worker
   ```

4. Wait for a recorded baseline for each inbox and verify there were zero Telegram
   alerts. Stop the worker and wait for it to exit. Add and verify arrival of two
   messages in each inbox before restarting the worker. On the first eligible check
   for each account, expect one count-of-two alert, no mail details, and unchanged
   read flags.
5. Restart the worker. Check that empty runs send nothing and previously
   acknowledged messages do not reappear. Inspect safe database evidence using the
   [data model](data-model.md). Record scoped, observed outcomes only.
6. Restart polling. Confirm pause for Shop and note when it takes effect. Send mail
   to both accounts after the pause. With the worker running, observe at least one
   full configured interval (one minute in this walkthrough) from the later of
   the pause taking effect or mail arriving. Confirm Support delivers its alert and
   Shop sends no alert or new dispatch attempt during that window. Confirm resume
   for Shop and check that it uses the saved boundary. Confirm deletion and verify
   only Support continues.
7. Leave crash, concurrency, namespace reset, authorization races, and ambiguous
   delivery to the deterministic automated fixtures unless those cases were
   explicitly exercised in a disposable environment. Keep unverified checks pending.

## Database evidence

Use the test database query tool and compare records with the task IDs and timestamps
from the walkthrough. A baseline or empty check has a completed occurrence and no
attempt. An acknowledged alert has a delivered batch and a delivered attempt.

```sql
SELECT task_id, due_at, status, reason
FROM scheduled_occurrences
WHERE task_type = 'email_monitor'
ORDER BY due_at DESC
LIMIT 20;

SELECT b.task_id, b.message_count, b.status AS batch_status,
       a.status AS attempt_status, a.finished_at
FROM mail_notification_batches AS b
LEFT JOIN execution_attempts AS a ON a.batch_id = b.id
ORDER BY b.updated_at DESC, a.started_at DESC
LIMIT 20;
```

## Verification record

| Check | Result |
| --- | --- |
| Pre-change baseline | 113 default and 15 PostgreSQL tests passed. |
| Locked toolchain and dependencies | uv 0.13.15 and CPython 3.13.18 verified. Checked lock and locked sync passed. |
| Ruff and strict Mypy | Lint, formatting, and type checks passed. |
| Default pytest suite | 157 passed. Includes the one-minute prompt and confirmation regression, singular and plural interval units, incomplete or conflicting schedules, IMAP command bounds, and account-scoped authorization. |
| PostgreSQL integration suite | 24 passed against a disposable PostgreSQL 18 instance. Includes migration preservation, concurrent provisioning and claiming, interrupted progress commits, restart, calendar schedules, revocation between read and send, and ambiguous Telegram recovery. |

## Live smoke test record

The Feature 006 operator reported the live results below, including confirmation of the
schedule interpretation fix. The local automated suite used controlled IMAP and Telegram
fixtures.

| Smoke check | Result |
| --- | --- |
| Natural-language schedule interpretation | Confirmed by the operator after the fix. The regression test exercises `Monitor shop every minute` as a one-minute schedule. |
| PostgreSQL and Alembic | Passed. PostgreSQL setup and migrations succeeded. |
| IMAP account registration | Passed. Both test accounts were registered. |
| New mail and Telegram delivery | Passed. New emails were detected and Telegram notifications arrived. |
| Worker restart and duplicate suppression | Passed. No notifications were repeated during the observed restart. |
| New mail after worker restart | Passed. The worker detected new emails after restarting. |
| Pause | Passed. Pausing `shop` stopped its alerts while `support` continued. |
| Resume | Passed. Resuming `shop` restored its notifications. |
| Delete | Passed. Deleting the `shop` monitor stopped its notifications. |
| Read-only message status | Pending. Compare message read flags before and after a live check. |
| Other live evidence | Pending. This includes detailed confirmation behavior, suppression of existing mail at baseline, exact count-only alert contents, and delivery status in PostgreSQL. |

## Remaining limitations

The interval fallback handles an explicit cadence at the end of a direct request,
such as `every minute` or `every hour`. Requests with missing or conflicting schedule
details still require clarification. Mailbox authentication uses passwords or app
passwords with verified implicit TLS. OAuth-only accounts are outside the current scope.

The pinned Telegram library still emits its existing retry-after deprecation warnings.
Duplicate provisioning detection compares configured endpoints and exact logins.
Different server names or login aliases that resolve to the same mailbox are outside
that check. Sparse UID ranges can take several scheduled checks to traverse. When an
unacknowledged Telegram send remains uncertain, the monitor requires review and the
batch is not automatically resent.
