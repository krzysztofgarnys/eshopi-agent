# Quickstart: Feature 005 Validation

Use this guide after implementation. No live credentials are needed for the automated cases.

## Local setup

1. From the repository root, follow the [README QA workflow](../../README.md#development-setup)
   and start the [local PostgreSQL service](../../README.md#start-postgresql-and-enable-task-management).
   Inject the database URL through the protected environment and apply
   `uv run --locked alembic upgrade head`.
2. Run `uv run --locked pytest`. Configure a dedicated disposable test database, then run
   `uv run --locked pytest -m postgres` using the
   [separate database test setup](../../README.md#run-postgresql-integration-tests).
3. Review the [worker and Telegram contract](contracts/scheduled-reminders.md) before any
   operator-run live verification. Use a test bot and test private chat with protected
   process environment values.

## Automated acceptance matrix

| Criteria | Exercise and expected evidence |
| --- | --- |
| SC-001 | Freeze the clock for interval, daily and weekly cases, including both DST boundaries. Follow due times across a worker restart with polling and model access unavailable. Verify a single send and the correct future UTC cursor. |
| SC-002 | Use two independent workers or sessions for the same task and occurrence. Crash before intent, after intent, and after confirmed completion. Verify the one-send rule and fencing. After restart and task deletion, verify history remains correlated to the task type, task ID, and due instant. |
| SC-003 | Migrate a Feature 004 enabled definition without a grant. Race pause, deletion, and regrant against dispatch authorization. Inject mismatched bot and recipient scope and an expired claim. Verify denied sends, grant generation checks and that resume schedules future work only. |
| SC-004 | Inject the retry matrix, including rate-limit delays within and beyond the deadline, a permanent rejection, lost response, expired dispatch permit and stale finalizer. Inspect attempts, review holds and zero unverified resends. |
| SC-005 | Recover a large backlog with a fake clock and over a page of due reminders. Assert bounded records and no per-slot loop, correct late/superseded outcomes, and no new claims after shutdown begins. Assert that an open retry blocks only later slots for its own task. |
| SC-006 | Run with content and credential sentinels. Inspect safe structured logs and stored reasons. An unknown handler must produce zero calls through the sender. Register a test-only handler and verify it uses the same scheduling and history path. |

## Optional live smoke test

**Status** Pending. Use a disposable database, a test bot, and the authorized private test
chat. Inject settings through the protected process environment. The polling process also
needs the existing opt-in task-management and model configuration.

1. Follow the [local PostgreSQL setup](../../README.md#start-postgresql-and-enable-task-management)
   and confirm Alembic upgraded the test database. Start polling with
   `uv run --locked python -m eshopi_agent.telegram_bot`.
2. Request a reminder named “Scheduler smoke” with text “Test reminder” every minute.
   Verify the preview explicitly authorizes recurring Telegram delivery, then reply directly
   with `/confirm`. Record the task ID and stop polling.
3. Start `uv run --locked python -m eshopi_agent.scheduled_worker` using the same database and
   Telegram identity. Verify one reminder for the first due slot in the test chat and a durable
   delivered outcome. In the Compose setup, inspect safe history from the same PowerShell
   environment used to start the database:

   ```powershell
   docker compose --env-file .env.example exec -T db psql -U $env:POSTGRES_USER -d $env:POSTGRES_DB -c 'SELECT task_id, task_type, due_at, status, reason FROM scheduled_occurrences ORDER BY updated_at DESC LIMIT 10;'
   ```

4. Restart the worker and check that the recorded occurrence does not send again. A new
   due slot is a separate occurrence. Restart polling, pause the reminder with confirmation,
   and verify subsequent slots cause no sends. Delete it and verify its earlier history
   remains. Stop both processes and record only the checks actually observed.

Use the automated PostgreSQL and mocked delivery tests for uncertainty and simultaneous
claims. Keep bot tokens, database credentials, confirmation tags, and reminder text out
of smoke-test evidence.

## Verification record

| Automated gate | Result |
| --- | --- |
| Pinned uv, Python patch version, checked lock, locked sync | Passed with uv 0.13.15 and Python 3.13.18. |
| Ruff lint and formatting | Passed for source, tests, and migrations. |
| Strict Mypy | Passed for source and tests. |
| Default Pytest suite | 113 passed, including mocked worker, Telegram, authorization, interval and calendar behavior. |
| PostgreSQL suite | 15 passed against isolated PostgreSQL 18.4, including 11 Feature 005 cases for migration, the three recurrence types, concurrent claims, restart recovery, ambiguous commit, lifecycle races, bounded backlogs, and retry exhaustion. |

Application QA used mocked Telegram and a native disposable PostgreSQL server. The live
Telegram and Docker smoke walkthrough remains pending.
