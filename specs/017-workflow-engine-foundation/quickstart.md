# Feature 017 Verification Guide

**Status** — Automated release verification passed on 2026-12-30. The operator’s manual E2E session is recorded below. T041 is PARTIAL.

## US1 checkpoint — 2026-12-30

- Baseline on `017-workflow-engine-foundation` before the milestone changes: Python 3.13.18, 383 default tests passed, Ruff lint and format passed, and mypy passed. Lock and QA commands follow [CI](../../.github/workflows/quality.yml) and the [repository integration setup](../../README.md#development-setup). PostgreSQL 18.4 used a fresh disposable instance for the milestone.
- Dependency lock validation passed with `uv lock --check --offline`. A full locked sync could not fetch the PyYAML 6.0.4 Windows CPython 3.13 wheel because network access was disabled and the wheel was absent from the local cache. Tests used the cached PyYAML 6.0.4 pure-Python modules and the application's restricted `SafeLoader` subclass. Clean installation was unverified at this checkpoint. The later operator verification closes T002.
- Automated QA passed with 415 default tests and 82 PostgreSQL integration tests. Ruff lint and format, mypy, and `git diff --check` passed. The PostgreSQL suite uses the selector event loop on Windows.
- Automated schema tests exercise fresh head and a populated 0015 upgrade, preserving the existing reminder, category and observation. They compare Alembic metadata, verify invalid lifecycle and scope combinations are denied, and test role restrictions including access to definition writes, step output and existing credentials.
- The owner import integration test verifies wrong actor, chat and bot denials, invalid-import rollback, concurrent same-content and different-content publication, normalized idempotency, and a fresh repository session reading pinned revisions after source removal. Execution was never started. The parser tests validate the example report and the non-email stock fixture without executing either.
- The operator CLI was exercised separately on a disposable schema in a local PostgreSQL database. It returned revisions 1 and 2, rejected an unsupported format version, and left both stored revisions available after the source was removed. Zero workflow runs were created. Migration-time grants were checked against distinct runtime roles. An empty 0016 schema downgraded to 0015. A downgrade was rejected when the two stored revisions were present and both survived. This check used no Telegram service.

### Import a definition

Use the deployed owner profile, including its Telegram identity settings and protected PostgreSQL connection. Use the bot's numeric ID and the authorized user's private chat ID. The command infers no authority from the YAML. The [operator contract](contracts/operator-workflows.md#protected-import) documents the scope and command arguments.

```powershell
uv run --locked --no-env-file python -m eshopi_agent.workflow_admin import --actor <actor-id> --chat <private-chat-id> --bot <bot-id> <local-yaml-file>
```

Record the returned `workflow-id@revision`. Import a changed definition to check that the revision increases. Reimport identical normalized content to check that the current revision is returned. A rejected import leaves the existing revisions available. Check with an owner read-only query on the disposable database.

```sql
SELECT d.slug, r.revision, r.imported_at
FROM workflow_definitions AS d
JOIN workflow_definition_revisions AS r ON r.definition_id = d.id
ORDER BY d.slug, r.revision;
```

## US2 checkpoint — 2026-12-30

Manual commands run under the configured Bot task mode. The authorized operator can list scoped revisions with `/workflows`, request a one-run preview with `/workflow_run <workflow-id>@<revision>`, reply directly with `/confirm`, and inspect the returned run reference with `/workflow_status <run-id>`. The status response contains run and attempt metadata. It omits step values and provider payloads. An authenticated repeat of a still-valid preview returns the original run reference. A Bot restart changes the in-memory signing key, so an older preview cannot be authenticated after restart.

Automated checkpoint evidence uses a signed Telegram command fixture, restricted Bot and Worker roles, and PostgreSQL 18.4. The default suite passed 417 tests. The full PostgreSQL regression suite passed 90 tests, and all 12 workflow PostgreSQL cases passed again after the parser startup change. Ruff lint and format, mypy, and `git diff --check` passed.

- The receipt, run, and ordered steps commit in the same transaction owned by `PostgresWorkflowRuns.admit`. The tests cover missing and invalid previews, foreign scope, concurrent repeats on the same receipt, unrelated receipts, and successful or rolled-back admission when the commit acknowledgment is lost. Bot commands do not call the model.
- The non-email stock fixture completed through a signed start, with the original YAML removed. The first step durably produced integer `4`, which reached the second step after reopening the Worker repository. Competing Worker turns could not execute a second step while the first was active. Denied scoped reads, missing handlers or contracts, and invalid outputs stop later steps.
- `PostgresWorkflowExecution` owns the Worker claim, intent and checkpoint transactions. The injected lost intent acknowledgment tests verify that an external handler is invoked only after confirming durable intent. An uncertain synthetic effect enters `review_required` without retry. A rolled-back intent remains unexecuted. Expired claims and recovery of persisted dispatch attempts are US4 work.
- At the US2 checkpoint, execution used synthetic adapters. Schedule commands and the daily report were outside that checkpoint. Real Telegram workflow execution was NOT RUN at that checkpoint.

### Clean locked install for T002

The sandbox retry resolved the lockfile, but Windows denied a package download with socket error 10013. The project owner subsequently ran a clean `uv sync --locked` outside the sandbox and reported exit code 0. This human verification closes T002. The following commands reproduce the clean-install check on a network-enabled checkout with uv 0.13.15. Use an unused environment path.

```powershell
Set-Location 'C:\git\eshopi-agent'
$env:UV_PROJECT_ENVIRONMENT = (Join-Path $PWD '.venv\feature017-operator-verify')
uv sync --locked
uv run --locked --no-sync --no-env-file python -c "import yaml; print(yaml.__version__)"
Remove-Item Env:UV_PROJECT_ENVIRONMENT
```

Local QA used the cached PyYAML 6.0.4 pure-Python modules for YAML imports. The isolated packaging check also confirms Bot and Worker can start importing their runtime modules without loading the YAML parser.

## US3 checkpoint — 2026-12-30

The project owner verified a clean `uv sync --locked` outside the sandbox with exit code 0. US3 QA used that environment and `uv pip check` confirmed compatible installed packages. The lockfile check, Ruff lint and format, mypy, and `git diff --check` passed. The default suite passed 422 tests. The full PostgreSQL regression suite passed 102 tests.

- The signed workflow schedule commands pin a definition revision and an authorization generation. `PostgresWorkflowSchedules.apply` and `.revoke` settle obsolete ready or claimed occurrences and the schedule cursor in one transaction. Tests cover pause, direct revocation, rebind, stale confirmation, and claim races. A foreign Worker cannot lease a workflow occurrence or write its cursor or missed-slot records.
- `PostgresScheduledStore.handoff_workflow` owns the atomic scheduled admission. Two concurrent Workers produced one pinned run and one completed occurrence. The scheduler created no delivery attempt. Injected failure after run insertion rolled back the run and its steps while retaining the original occurrence claim. Existing due-slot handling produced the expected missed local-time record across the Warsaw DST gap.
- Both published YAML examples ran through the formatter and notifier. The scheduled email report included the expected account and monitor counts, excluded foreign and unattributable monitors, and omitted aliases, hosts and message contents. The non-email stock fixture used the same path without the email adapter. Delivery tests used a fake Telegram sender.
- Revocation before the notification step blocked it. An uncertain synthetic notification retained its review-required result and blocked new slots for that grant generation. No automatic resend was attempted. Recovery of interrupted attempts and safe retries remain US4 work.
- US3 reused migration 0016 and its existing Bot and Worker roles. No schema change was required. Live Telegram end-to-end verification was NOT RUN at that checkpoint.

## US4 checkpoint — 2026-12-30

The default suite passed 422 tests. The targeted PostgreSQL suite passed 43 tests, including 13 US4 cases and the existing workflow execution, scheduling, and legacy scheduler repository cases. Ruff lint and format, mypy, and `git diff --check` passed.

- `PostgresWorkflowExecution` owns the claim, intent, checkpoint, and reconciliation transactions. An expired pre-intent claim becomes ready again and its old attempt remains in history as abandoned. Completed steps stay checkpointed, so a reopened Worker continues from their stored outputs.
- After uncertain dispatch or lease expiry, recovery uses a fresh claim token and preserves the attempt number, original dispatch token and intent timestamp. Re-leasing recovery does not extend the fixed window. The tests fence both stale dispatch results and stale recovery results. A recovery claim cannot obtain a send permit.
- A registered read-only verifier can report application, proved non-application, or uncertainty. Tests used synthetic verification. Positive evidence preserves the acknowledgment even when the returned output fails validation. An empty lookup does not prove that the original operation cannot still take effect. The production Telegram adapter has no reliable lookup for an unacknowledged send, so that outcome goes to `review_required` without redispatch.
- Safe retries use the existing bounded delivery policy, honor the provider's longer delay, and recheck the grant and the elapsed budget before a new invocation. Tests cover revoked effect and read grants, retry exhaustion, and a Worker that comes back after the budget expires.
- Unresolved scheduled work holds the still-current generation in the same commit as the review-required result. A concurrent rebind leaves the new generation active. Telegram catalog and status tests verify the held state and safe reason codes without displaying provider references or raw data.
- This checkpoint reused migration 0016 and its role grants. Live Telegram E2E and release verification were NOT RUN at that checkpoint.

## Setup for full feature verification

Run the automated checks against a disposable PostgreSQL test database. Use the existing administrator helper for `ESHOPI_TEST_DATABASE_URL` and the separate setup below for live checks.

```powershell
uv lock --check
uv sync --locked
uv pip check
uv run --locked --no-env-file ruff check src tests
uv run --locked --no-env-file ruff format --check src tests
uv run --locked --no-env-file mypy src tests
uv run --locked --no-env-file pytest -q
$env:ESHOPI_TEST_DATABASE_URL = New-E2EDatabaseUrl -Role eshopi_e2e_admin -Database eshopi_test
# Use a selector loop for the asynchronous PostgreSQL tests on Windows.
uv run --locked --no-env-file python -B -c "import asyncio, pytest; asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy()); raise SystemExit(pytest.main(['-m','postgres','-q']))"
Remove-Item Env:ESHOPI_TEST_DATABASE_URL
git diff --check
```

Follow the [repository integration setup](../../README.md#development-setup) and [operator contract](contracts/operator-workflows.md). Keep protected URLs, tokens and message content out of evidence.

## Manual Telegram walkthrough

Use the disposable database, administrator shell, E2E Bot identity and separate runtime profiles from [E2E setup](../../docs/e2e-test-plan.md#2-inject-protected-settings-migrate-and-grant-access). Use synthetic mailboxes and a dedicated private Telegram chat. Keep tokens, database URLs, aliases and provider payloads out of the evidence. Run the populated upgrade on a disposable copy of a Feature 016 database at `0015_semantic_gap_categories`. Run the clean-install check separately on an empty disposable database.

### 1. Migrate to 0016 and import the report

Stop the Bot and all Workers before upgrading. In the administrator terminal, define `New-E2EDatabaseUrl` and `Read-E2ESecret` as shown in the E2E setup. For the populated upgrade, capture the pre-migration version and the legacy counts shown below. The clean database has no legacy counts to preserve.

```powershell
Set-Location 'C:\git\eshopi-agent'
uv sync --locked
$env:ESHOPI_DATABASE_URL = New-E2EDatabaseUrl -Role eshopi_e2e_admin -Database eshopi_e2e
uv run --locked --no-env-file alembic current
uv run --locked --no-env-file alembic upgrade 0016_workflow_engine
uv run --locked --no-env-file alembic current
uv run --locked --no-env-file alembic check
docker cp docs/credential-store-grants.sql eshopi-e2e-pg18:/tmp/credential-store-grants.sql
docker exec eshopi-e2e-pg18 psql -X -U eshopi_e2e_admin -d eshopi_e2e -v ON_ERROR_STOP=1 -f /tmp/credential-store-grants.sql
```

Expect head `0016_workflow_engine`, six workflow tables and the same legacy counts on the populated upgrade. Use the administrator SQL session below before and after the migration. On the clean install, run the workflow-table and role checks after migration.

```powershell
docker exec -it eshopi-e2e-pg18 psql -X -U eshopi_e2e_admin -d eshopi_e2e -v ON_ERROR_STOP=1
```

```sql
BEGIN READ ONLY;
SELECT current_database(), version_num FROM alembic_version;
SELECT (SELECT count(*) FROM tasks) AS tasks,
       (SELECT count(*) FROM email_accounts) AS accounts,
       (SELECT count(*) FROM mutation_receipts) AS receipts,
       (SELECT count(*) FROM capability_gap_observations) AS gap_observations,
       (SELECT count(*) FROM capability_gap_categories) AS gap_categories;
-- Run the remaining checks after migration.
SELECT tablename FROM pg_tables
WHERE schemaname = 'public' AND tablename LIKE 'workflow_%' ORDER BY tablename;
SELECT has_table_privilege('eshopi_bot','workflow_definition_revisions','SELECT') AS bot_read,
       has_table_privilege('eshopi_bot','workflow_definition_revisions','INSERT') AS bot_import,
       has_column_privilege('eshopi_bot','workflow_step_runs','output','SELECT') AS bot_raw_output,
       has_column_privilege('eshopi_worker','workflow_runs','manual_delivery_key','INSERT') AS worker_manual_start,
       has_column_privilege('eshopi_worker','workflow_runs','occurrence_id','INSERT') AS worker_scheduled_start;
COMMIT;
\q
```

Expect true only for `bot_read` and `worker_scheduled_start`. In the owner terminal, enter the same authorized actor and disposable Bot token used by the runtime profiles. Extract the first YAML example verbatim from the [definition contract](contracts/workflow-definition.md). Provision the synthetic accounts and one monitored inbox via the [E2E setup](../../docs/e2e-test-plan.md#3-provision-two-accounts-and-check-isolation) if the disposable database is empty.

```powershell
$env:TELEGRAM_AUTHORIZED_USER_ID = Read-Host 'Authorized disposable Telegram user ID'
$env:TELEGRAM_BOT_TOKEN = Read-E2ESecret 'Disposable Telegram Bot token'
$actor = [long]$env:TELEGRAM_AUTHORIZED_USER_ID
$botId = [long](($env:TELEGRAM_BOT_TOKEN -split ':', 2)[0])
$source = Join-Path ([IO.Path]::GetTempPath()) "feature017-$([guid]::NewGuid()).yaml"
$contract = Get-Content -Raw -Encoding utf8 specs/017-workflow-engine-foundation/contracts/workflow-definition.md
$example = [regex]::Match($contract, '(?s)```yaml\r?\n(.*?)\r?\n```')
if (!$example.Success) { throw 'Reference YAML missing' }
$yaml = $example.Groups[1].Value
[IO.File]::WriteAllText($source, $yaml)
uv run --locked --no-env-file python -m eshopi_agent.workflow_admin import --actor $actor --chat $actor --bot $botId $source
uv run --locked --no-env-file python -m eshopi_agent.workflow_admin import --actor $actor --chat $actor --bot $botId $source
[IO.File]::WriteAllText($source, $yaml.Replace('name: Daily Email Monitoring Report', 'name: Daily Email Monitoring Report v2'))
uv run --locked --no-env-file python -m eshopi_agent.workflow_admin import --actor $actor --chat $actor --bot $botId $source
[IO.File]::WriteAllText($source, $yaml.Replace('format_version: 1', 'format_version: 2'))
uv run --locked --no-env-file python -m eshopi_agent.workflow_admin import --actor $actor --chat $actor --bot $botId $source
if ($LASTEXITCODE -eq 0) { throw 'Invalid version was accepted' }
Remove-Item -LiteralPath $source
Remove-Item Env:TELEGRAM_BOT_TOKEN, Env:TELEGRAM_AUTHORIZED_USER_ID, Env:ESHOPI_DATABASE_URL
```

Expect `daily-email-monitoring-report@1` twice, then `@2`, then a rejection. The SQL below should show two revisions. Continue with the YAML source removed.

### 2. Confirm, replay, and check scope

Use separate terminals and existing protected E2E profiles. Enable task management for the Bot. Run only one Bot polling process. Start the Worker in its own terminal using the same Bot identity and authorized actor as the Bot.

```powershell
# Bot terminal
.\scripts\setup-env.ps1 -Role Bot -Environment E2E -Start
# Worker terminal
.\scripts\setup-env.ps1 -Role Worker -Environment E2E -Start
```

| Telegram action | Expected observation |
| --- | --- |
| `/workflows` | Both revisions are visible in the authorized private chat. A second account and a group receive no protected response. |
| `/workflow_run daily-email-monitoring-report@1` | Signed one-run preview with pinned revision, authorized actions and private destination. No run until confirmation. A standalone `/confirm` creates no run. |
| Reply directly to that preview with `/confirm` | One run reference. Reply again to the same preview before expiry and expect the same reference. A forwarded or expired preview creates no run. |
| `/workflow_status <run-id>` | Three successful steps in order, pinned revision 1 and one report. Foreign-scope status cannot disclose the run. Compare report counts to the synthetic inventory. |
| `/skills` and `/gaps` | Existing reports remain available with workflow support active. Workflow skills do not become model-callable. |

### 3. Schedule, pause, rebind, and restart

Start a second Worker with the same protected E2E profile. Generate a daily UTC command with time to confirm.

```powershell
$clock = [DateTime]::UtcNow.AddMinutes(5).ToString('HH:mm')
"/workflow_schedule daily-email-monitoring-report@1 daily $clock UTC"
```

Paste the printed command into Telegram and reply directly with `/confirm`. Wait for the slot and inspect the SQL below. Expect one occurrence, one pinned run and one confirmed report despite the two Workers. Stop both Workers with Ctrl+C and restart them. Inspect the same run with `/workflow_status <run-id>` and verify the completed slot is never resent.

Send `/workflow_pause daily-email-monitoring-report` and confirm. Check the paused binding and empty cursor. Send `/workflow_schedule daily-email-monitoring-report@2 interval 2` and confirm. Inspect the new generation, pinned revision 2 and its first future due time. After observing the first report, pause again and stop the disposable workers. Check that the old generation has no open pre-handoff occurrences.

### 4. Read-only workflow evidence

Reopen the administrator SQL session from step 1. Enter the numeric actor and Bot IDs when prompted. Keep run references and safe state codes in the evidence. Avoid selecting step inputs, outputs, claim tokens or provider references.

```sql
\prompt 'Authorized actor/private chat ID: ' actor_id
\prompt 'Disposable Bot ID: ' bot_id
BEGIN READ ONLY;
SELECT d.slug, r.revision, r.imported_at
FROM workflow_definitions d JOIN workflow_definition_revisions r ON r.definition_id = d.id
WHERE d.actor_id = :'actor_id'::bigint AND d.chat_id = :'actor_id'::bigint
  AND d.bot_id = :'bot_id'::bigint
ORDER BY d.slug, r.revision;
SELECT d.slug, v.revision, t.state, t.next_due_at, b.grant_id, g.held_at, g.hold_reason
FROM workflow_schedule_bindings b
JOIN workflow_definitions d ON d.id = b.definition_id
JOIN workflow_definition_revisions v ON v.id = b.revision_id
JOIN tasks t ON t.id = b.task_id
LEFT JOIN reminder_delivery_grants g ON g.task_id = b.task_id
WHERE d.actor_id = :'actor_id'::bigint AND d.chat_id = :'actor_id'::bigint
  AND d.bot_id = :'bot_id'::bigint;
SELECT r.id, d.slug, v.revision, r.trigger_kind, r.status, r.safe_reason,
       r.grant_id, r.created_at, o.due_at, o.status AS occurrence_status,
       o.reason AS occurrence_reason
FROM workflow_runs r
JOIN workflow_definitions d ON d.id = r.definition_id
JOIN workflow_definition_revisions v ON v.id = r.revision_id
LEFT JOIN scheduled_occurrences o ON o.id = r.occurrence_id
WHERE r.actor_id = :'actor_id'::bigint AND r.chat_id = :'actor_id'::bigint
  AND r.bot_id = :'bot_id'::bigint ORDER BY r.created_at;
SELECT r.id, s.position, s.step_id, s.status, s.safe_reason, s.attempt_count,
       a.number, a.outcome, a.intent_at, a.finished_at
FROM workflow_runs r JOIN workflow_step_runs s ON s.run_id = r.id
LEFT JOIN workflow_step_attempts a ON (a.run_id, a.position) = (s.run_id, s.position)
WHERE r.actor_id = :'actor_id'::bigint AND r.chat_id = :'actor_id'::bigint
  AND r.bot_id = :'bot_id'::bigint ORDER BY r.created_at, s.position, a.number;
SELECT o.due_at, o.grant_id, o.status, o.reason
FROM scheduled_occurrences o JOIN workflow_schedule_bindings b ON b.task_id = o.task_id
JOIN workflow_definitions d ON d.id = b.definition_id
WHERE d.actor_id = :'actor_id'::bigint AND d.chat_id = :'actor_id'::bigint
  AND d.bot_id = :'bot_id'::bigint ORDER BY o.due_at;
COMMIT;
\q
```

For crash and uncertainty verification, use the synthetic PostgreSQL tests in
`tests/test_workflow_recovery.py` and `tests/test_workflow_retry.py`. Do not deliberately
interfere with a real Telegram send. The non-email stock example uses a test-only
skill and is covered by the automated scheduler fixture. The normal Worker does
not register that fixture. Record live recovery and non-email live execution as
**NOT RUN** unless independently performed and evidenced.

## Operator-reported manual E2E results

| Scenario | Result | Observed evidence |
| --- | --- | --- |
| YAML import, identical reimport, versioning, and unsupported format rejection | PASS | Import and idempotency verified. Revisions 1 and 2 both executed successfully. The invalid format was rejected. |
| Manual workflow start and confirmation | PASS | Three successful manual runs were recorded. |
| Replay protection and expired confirmation | PASS | Replay protection worked and the expired confirmation was rejected. |
| Sequential workflow execution | PASS | All three steps completed successfully. |
| Scheduling, pause, and revision rebind | PASS | Two successful scheduled runs and two completed occurrences were recorded. The final schedule was paused. |
| Unauthorized Telegram user | PASS | Access was denied. |
| Skills and capability gap reports | PASS | Existing reports continued to work. |
| PostgreSQL runtime role permissions | PASS | The operator verified the role permission checks. |
| Group chat isolation | NOT RUN | No observations supplied. |
| Forwarded preview rejection | NOT RUN | No observations supplied. |
| Two-worker concurrency | NOT RUN | Two completed occurrences establish scheduled execution. Concurrent Worker behavior was not evidenced in the live session. |
| No duplicate delivery after restart | NOT RUN | Delivery counts across a restart were not supplied. |
| Live installation and migration checks, malformed or forward-reference YAML, and execution after source removal | NOT RUN | Separate live observations were not supplied. Automated and local rehearsal evidence is recorded separately. |
| Live fault recovery, retry and non-email reference execution | NOT RUN | Covered by automated tests. No live observations supplied. |

The operator reported **five successful workflow runs**, comprising **three manual** and **two scheduled** runs. Both scheduled occurrences completed. Revisions 1 and 2 executed successfully, and the final schedule was paused. The supplied record contains no per-run identifiers or delivery counts.

## Release evidence and human review

The full locked run used Python 3.13.18 and PostgreSQL 18.4. Lockfile validation,
locked synchronization, compatibility checks for all 43 installed packages, Ruff
lint and format, mypy, and `git diff --check` passed. The default suite passed
**422 tests** and the full PostgreSQL suite passed **115 tests**. The three
legacy PostgreSQL cases extended afterward were rerun successfully on the final
test files. Developer-marked comments were verified verbatim.

The local walkthrough rehearsal upgraded a disposable 0015 database seeded with
a legacy reminder. Migration 0016 preserved it, exposed six workflow tables and
passed the documented privilege checks and `alembic check`. The report importer
returned `@1`, `@1`, and `@2`, rejected the unsupported format version, and
left both revisions readable after removal of the YAML source. The read-only
SQL ran successfully. No live Bot or Worker was started for this rehearsal.

| Acceptance criterion | Automated evidence | Operator-reported manual evidence |
| --- | --- | --- |
| SC-001 import and immutable versions | [Definition validation](../../tests/test_workflow_definitions.py), [concurrent revision publication and reload](../../tests/test_workflow_import_repository.py), and [0015 upgrade, fresh head and grants](../../tests/test_workflow_schema.py) | PASS for import, idempotency, versioning and invalid format rejection. Separate installation and reload checks NOT RUN. |
| SC-002 manual admission and ordered handoff | [Telegram confirmation and command routing](../../tests/test_workflow_telegram.py), [atomic receipt replay](../../tests/test_workflow_run_repository.py), and [durable step handoff](../../tests/test_workflow_execution.py) | PASS for confirmation, replay, expiry and all three steps. Forwarded preview rejection NOT RUN. |
| SC-003 scheduled delivery | [Two Workers, one pinned run, fake sender, pause and rebind races, rollback and DST](../../tests/test_workflow_scheduling.py) | PASS for scheduling, pause and rebind. Two-worker concurrency and no duplicate delivery after restart NOT RUN. |
| SC-004 interrupted execution and safe retries | [Recovery fencing and commit faults](../../tests/test_workflow_recovery.py), [retry bounds, revocation and proof of non-application](../../tests/test_workflow_retry.py) | NOT RUN |
| SC-005 denial, isolation and protected data | [Runtime roles](../../tests/test_workflow_schema.py), [scope and signed preview tests](../../tests/test_workflow_telegram.py), and [scoped scheduling and reports](../../tests/test_workflow_scheduling.py) | PASS for unauthorized user denial and PostgreSQL role permissions. Group isolation NOT RUN. |
| SC-006 domain independence | [Both YAML examples through the same scheduler and engine with a fake sender](../../tests/test_workflow_scheduling.py) and [adapter outcomes](../../tests/test_workflow_adapters.py) | NOT RUN |

The [canonical transaction model](data-model.md#transactions-and-concurrency) and
[database operation inventory](../../docs/database-operation-inventory.md#workflow-transactions)
identify the transaction owners for publication, admission, scheduling, and execution.
Backward-compatibility evidence includes legacy reminder dispatch and shutdown,
mail monitoring, outbound uncertainty, and Feature 016 report routing. The legacy
shutdown and report regressions exercise workflow support in the runtime path.

Human review accepted the implementation and the observed verification results.
The remaining manual scenarios were deferred. Their status remains NOT RUN and
T041 stays open as PARTIAL.
The original local rehearsal, automated results, and subsequent operator session
are recorded separately. Telegram cannot reliably verify an unacknowledged send,
so the Worker requires review and never automatically resends that attempt.

## Coverage by requirement

| Evidence | Required checks |
| --- | --- |
| FR-001–003, SC-001 | Valid YAML, empty/over-limit step lists, valid boundary lists, duplicate keys, aliases/tags, oversized/deep input, unsupported versions, forward/self/missing/indexed references, incompatible or optional output fields, missing exact skill version. Concurrent import, identical normalized import, persistence after source removal and restart. |
| FR-004, FR-007–008, SC-005 | Manual and scheduled confirmation boundaries including expiry, wrong bot/actor/chat, revocation between steps, and unrelated approvals. Read-only list/status with zero model calls. Compare Bot tool definitions before and after registration and confirm workflow-only entries stay absent. Data isolation from foreign monitor grants. |
| FR-005, FR-010, SC-002–003 | Shared occurrence and run identity across competing Workers and replay. Pinned schedules and runs after importing a new revision. Test due-slot skip, long active run, and DST using the existing fixtures. A valid manual replay returns the same reference. Under commit uncertainty, verify the receipt/run pair before reporting success. A distinct authorized delivery is independent. Exercise pause, direct grant revocation and rebind with ready and claimed occurrences. A foreign Worker must leave the cursor and missed-slot records unchanged. |
| FR-006, FR-009, FR-012, SC-006 | Exact sequence and typed handoffs in both examples, including third-step notification. Disabled email configuration on non-email fixture. Fail closed on invalid output, and verify safe aggregate counts and history. |
| FR-011, SC-004 | Interrupt before intent, during dispatch and after successful output checkpoint. Inject a lost commit response at admit, intent or finish. Race a late dispatch result with reconciliation takeover, and a late reconciliation result with recovery lease replacement. Verify stale tokens, retry bounds, revocation before retry, known delivery with unusable output, and unverifiable delivery with no resend or downstream progression. |
| FR-013 | Run existing reminder, mailbox monitor, outbound send, task command, feedback, and Skills Registry suites. Confirm legacy lists and mutations exclude schedule-only workflow rows and pre-existing migration rows survive. |

The manual walkthrough supplements the controlled authorization, database concurrency and crash assertions. Record observed counts, revision, safe status and whether external delivery was confirmed. Keep all unexecuted tests marked NOT RUN.
