# Validation guide for the implemented feature

**Verification scope.** The baseline and persistence checks below cover T001 through T011 only. Feature 018 workflow execution and live Telegram checks remain **NOT RUN**. The spec examples are review inputs. The later acceptance suite must import the actual delivered files.

## T001 before schema changes (2027-01-01)

At `eeb5daa8d870f6418f5cd4c105dcaad926fe274f`, Python 3.13.18, the selected 017 baseline used
`python -B -m pytest -q --tb=short tests/test_workflow_definitions.py tests/test_workflow_schema.py tests/test_workflow_scheduling.py tests/test_email_monitor_repository.py`.
Default selection passed 29, deselected 21 (cache write warning). With `-m postgres -x -p no:cacheprovider` on a newly initialized, loopback-only PostgreSQL 18.4 cluster, 21 passed, 29 deselected, three existing Alembic reflection warnings. A connection hook checked the random disposable database, port, owner login, generated schemas and restricted roles. Initial harness attempts stalled on redirected server logging and failed on the async cursor context manager. The completed run removed the blocked server log pipe and closed the preflight cursor explicitly. No live Telegram, IMAP or provider checks were run. Feature 017 T041 remains partial.

## Persistence verification

On the disposable PostgreSQL 18.4 server the migration suite exercised fresh installation, populated 0016 upgrade, failed conversion with transaction rollback, metadata comparison, empty downgrade, reversible count-only projections and refusal after cursor advancement. It compared all original columns of the seeded classifications, cursors, batches, grants, workflow history, receipts and reply rows. The migration keeps ambiguous sources or delivery evidence on hold. Missing reception history remains unknown.

The 2027-01-01 verification run passed 422 default tests and 127 PostgreSQL tests. The final focused run passed 13 tests including one additional v1 import and receipt replay test added after the full PostgreSQL run began. The focused count overlaps the full suite. Ruff lint and formatting, mypy and Git whitespace checks passed. The uv executable was unavailable. A separate metadata check matched all 43 installed distributions and project and development pins to `uv.lock` and validated active dependencies. Telegram deprecation and Alembic reflection warnings remain.

Run `python -B -m pytest -m postgres tests/test_feature018_fixtures.py tests/test_feature018_migration.py tests/test_feature018_roles.py tests/test_launcher_validation.py` with the disposable profile below. Two independent processes exercise Alembic isolation. The separate direct-login launcher check requires a fresh private loopback cluster, a disposable database named `f018_<random hex>_test`, the test owner `f018_owner` and explicit test-only `FEATURE018_PRIVATE_CLUSTER=1`. It creates a separate database and requires all four fixed role names to be unused. Without this isolated cluster the direct-login test skips. Never enable this test on a shared server.

Keep deployment writers quiescent. The new schema alone does not cut over live writers or authorize automated AI use. A physical downgrade refuses independent evidence. Use the approved operational handoff and backup procedure for a populated deployment.

### R1 through R9 verification (2027-01-01)

The final default selection passed 422 tests with 138 deselected. The full PostgreSQL selection passed 138 with 422 deselected in 256.47 s on a fresh PostgreSQL 18.4 private cluster with the direct-login check enabled. No failures or skips. The 20 focused migration, role, launcher and monitor-handoff cases overlap this count. Tests used the project virtual environment with Python 3.13.18, pytest cache disabled, and the Windows selector event loop. The server stopped after each run. Six default warnings and 16 PostgreSQL warnings concerned Telegram deprecation or Alembic reflection.

Ruff lint and format checks passed for src, tests, scripts and alembic (235 files). Mypy passed for src and tests (216 files). Git whitespace checks and untracked-file inspection passed. Deployment and migration grant blocks match. Neither uv nor virtual-environment pip was available. Direct distribution metadata checks validated 43 installed pins, active requirements and project/development declarations against uv.lock. Live services and T036 settlement were not exercised.

### Review rehearsal for revision 0017

The review used unpublished 0017 on a new loopback-only PostgreSQL 18.4 cluster on Windows, with JIT off, local storage and no application writers. No operational or E2E database was queried. Git contained no published 0017 and the available application history showed disposable runs only. If a separate deployment has already installed an earlier 0017, do not replay this file there. Inventory that schema and use a reviewed forward revision to reconcile existing evidence.

**Reproduction.** Start the isolated 0016 fixture from `tests/fixtures/feature018.py`. Use the two seeded mailbox identities, grants, workflow run, revision, receipt history and two pending batches. For each mailbox move the two pending UIDs to 10043 and 10044, with one pending classification at 10043 and the cursor at 10044. Generate 2,000 preceding five-UID batches from UID 43 in five-minute slots with distinct historical occurrences, batch IDs and delivered attempts. Give each batch one important and four spam outcomes, all terminal before dispatch. Analyze the three populated history tables. Run the actual Alembic upgrade on the fixture connection with statement_timeout 5 s and lock_timeout 3 s. Capture plans with session-local auto_explain at 40 ms with analyze on and node timing off. Use a second private connection to sample granted AccessExclusiveLock on email_classifications for the migration PID every 10 ms. Compare pg_current_wal_insert_lsn before upgrade and after commit. This measures cluster WAL, including catalog work.

**Final isolated run.** 20,002 classifications, 4,002 batches, 4,002 monitor occurrences and 4,000 delivered attempts yielded 4,000 delivered attention fences. Wall time was 5.820 s. First to last of 488 positive lock samples spanned 5.654 s. The interval from just before the classification ALTER group through commit was at most 5.774 s. WAL increased by 68,770,672 bytes (65.6 MiB). These observations apply only to this synthetic data shape and machine.

| Statement | Observed plan | Duration |
| --- | --- | ---: |
| Insert distinct sources | Union and subquery scan | 810 ms |
| Attach source identities | Hash join | 824 ms |
| Elect equivalent canonical results | Merge join with ranked results | 911 ms |
| Set source disposition | Hash join | 1,485 ms |
| Populate attention fences | Aggregated membership, windowed attempts, sort and unique | 184 ms |
| Hold ambiguous identities | Bounded lateral UID index probes and nested loop | 97 ms |

An earlier synthetic trial with the same classification count exposed two joins discarding about 40 million pairs each and a notice insert exceeding the inherited five-second limit under a diagnostic 30-second session setting. Trigger timing at 10,002 rows attributed 3.38 s to the composite classification FK alone. Filtering out cleared pending arrays, bounding probes by the legacy 256-UID scan, refreshing statistics and validating the FK over the populated set removed those costs. FK validation still occurs before commit.

**Maintenance guidance.** Quiesce writers and drain long readers first. For a comparable rehearsal allow at least 60 seconds for the schema transition and validation, separate from backup and restore time. Keep a 3 s lock timeout to fail fast. The measured run fit the inherited 5 s per-statement limit. For additional headroom use 15 s per statement only on the migration connection if needed, via a transaction-local setting on the supplied Alembic connection. Do not change global or runtime defaults. Rehearse again with deployment-sized counts, representative skew, disk and WAL capacity and a verified recovery point before choosing a production window. Abort and investigate contention or timeout rather than retrying through live writers.

**Review checks.** Include `tests/test_email_classification_repository.py` for the real legacy handoff and two-session source-lock test. The scheduled store owns the cursor, batch and classification writes in one transaction. Duplicate sources retain original results or unresolved work without acquiring a new notification permission. The migration and role suites cover ORM-readable unknown intervals, later-occurrence dispatch, count fallback, lost membership, revision substitution, restricted admission and provenance, and downgrade exclusion of concurrent writers. The owner-seeded exhaustion row tests schema shape and deduplication only. Positive atomic publication through accounting remains required in T036.

## Prerequisites and automated checks

Use the repository's locked Python 3.13 environment and the existing disposable PostgreSQL fixture with an externally supplied `ESHOPI_TEST_DATABASE_URL` whose database name ends in `_test`. The fixture creates an isolated schema and exercises real transaction boundaries. Use separate owner, Bot and Worker roles and the project's protected launch profiles. Do not put credentials in the workflow, test log or command arguments. [Repository setup](../../README.md) · [Telegram and mailbox test setup](../../docs/e2e-test-plan.md)

### PostgreSQL isolation

Require a disposable `_test` database allowlist before setup. Allocate a new UUID schema and unique restricted role names per suite instance. Each test's racing sessions share that schema, committed seed and policy identity. Independent runs use different schemas and distinct operator IDs for database-wide advisory keys. Never concurrently migrate one schema or share an Alembic context across threads. Run parallel migrations in separate processes with dedicated connections and version tables scoped to their respective schemas. Run performance sampling alone on a disposable database after warmup, with contention only from the stated clients.

Use the existing test-only scoped store and restricted-role fixtures. The application's CONNECT_ARGS replaces URL options. Compose the trusted generated search_path and existing statement/lock limits (5000/3000 ms) in the effective test connection options and retain the five-second connection timeout. Check current_database(), current_schema(), current_user, both timeout settings and the schema of the resolved version/target tables on checkout, including new pools and lost-ACK verification sessions. Check names before DDL and object resolution after creation. Fail before writes on mismatch. Apply grants and fixed routine paths to that schema. For unmodified subprocesses or public-qualified launcher checks use dedicated disposable databases with independent roles and no competing suite. Never redirect shared public objects.

Start two suites concurrently with identical object names and different sentinel rows. Upgrade, mutate, roll back and tear down one. Assert the other's version, permissions, sentinel and lock progress survive and shared public remains untouched. Stop workers, dispose pools and drop only that fixture's generated objects and roles, even on failure. Record safe isolation evidence or mark PostgreSQL checks NOT RUN.

### Automated commands

Run from the repository root in the test profile:

```powershell
uv sync --locked
uv run --locked --no-env-file ruff check src tests
uv run --locked --no-env-file ruff format --check src tests
uv run --locked --no-env-file mypy src tests
uv run --locked --no-env-file pytest
uv run --locked --no-env-file pytest -m postgres
```

| Evidence | Setup and assertion | Coverage |
| --- | --- | --- |
| Parser, contract and approval | Unit-test exact v1 bytes and normalized v2 including all param types, omitted optionals, bad defaults, extra assignments, invalid strings, mixed bindings, path/kind mismatches, protected-input errors and expired/stale signatures. Check no publication for unequal literals or disjoint ranges. For literal 3 and a parameter with range 1–5 and default 2, verify import succeeds, omission blocks both previews and supplying 3 passes. | V1, V4, V16 |
| Actual-file composition | Use the owner importer on each production file, then a fifth checked-in fixture at `tests/fixtures/workflows/two-report-formats.yaml` on the same build. Use existing statistics, two formatters with different literal titles and one notifier bound to the first. Import a second revision reversing the independent formatters and binding to the other. Compare stored skill/version/order, bound values, output title and call counts. Remove disposable source copies, start fresh worker sessions, execute both stored revisions. Exercise v1 manual/scheduled history in the same schema. | V2, V3, V11 |
| Consent and lifetime | Create two schedules, rebind/pause one by UUID, race two direct confirmation updates for one preview and compare UUIDs, then use a new preview with equal non-writer parameters, handoff and revoke. Deny foreign/changed account and grant IDs. Start an authorized auto-draft then revoke after model dispatch; no stale publication, zero SMTP and no duplicated ready notice. | V4, V6, V10 |
| Processing and case evidence | Controlled UID windows, empty/all categories, withheld summaries, repeated/deferred/uncertain notices, threshold boundary, draft-only and accepted/uncertain send fixtures. Resolve/reopen under two sessions while worker claims the same source. Assert transition count and independent later-message eligibility. Seed 23 draft and 43 overdue candidates, verify 10/10/3 and 20/20/3, and progress with limit 1 and an older failing item. Use a repeated-selector YAML variant with 2 of 3 slots used. Restart and permit only one new message. Verify a separate purpose can select 2 and that selection alone leaves daily AI totals unchanged. | V5–V7, V12, V13 |
| Calendar reporting and status | Pin original due time across both Warsaw DST transitions. Test UTC/override and missing historical coverage, incomplete vs unclassified, zero day and delayed delivery. Controlled-clock run 30 s, step 20 s; two confirmed calls, optional token observations and one unknown intent. Reconcile twice; verify zero duplicate usage and no sensitive sentinel in diagnostics. | V8, V17 |
| Migration, rollback and permissions | Start at 0016 with populated legacy data; upgrade via actual Alembic. Assert original revision digests, receipts, pending UIDs, prompt evidence, grant/claim fences and terminal states. Test conflicting cursors, UIDVALIDITY review, gap with neither task present, reverse transfer and refused lossy downgrade. Use role connections to test denied raw workflow output, immutable history updates, policy edits, unauthorized mailbox reads and credential reads as applicable. Preserve authorized existing draft review. | V9–V11 |
| Pending notice recovery | In Phase 7 seed committed draft evidence for T040. Use the actual draft producer in Phase 9 and both at T072. Stop after classification/draft commit before the designated notification step, then restart under the same authority or revoke it. Check persisted obligations, safe suppressions, dispatch count and unchanged AI call count. Exercise a committed uncertain send and variants with the notification step removed. | V18 |
| Concurrent quota and faults | Synchronize two real worker connections with barriers around permit, commit ACK and settlement; stub transport records actual calls. Use ceilings 3/2 and compete for last unit across mailboxes, original legacy route and manual workflow. Check every transition in the [attempt table](contracts/email-operations.md#authoritative-attempt-transitions). Inject crash before intent, ambiguous intent commit, crash after network but before evidence, late authoritative response, proof of no submission, concurrent settlement, UTC rollover and lowered policy. Check committed attempt states and derive held/charged independently. Repeat with a populated accounting day to measure query and lock overhead of the indexed count. With cap 2 and five sources, verify two calls, three pending, one notice, next-day continuation and no uncertain resends. | V10, V14, V15, V19 |

Use a fresh transaction/connection after each injected commit loss to distinguish rollback from a successful commit with lost acknowledgment. Exercise both directions. Compare logical source/notice and dispatch IDs to provider-double observations. Testing two coroutines sharing one SQLAlchemy session does not demonstrate database concurrency. Preserve Feature 017’s deferred live scenarios and T041 status in its [quickstart](../017-workflow-engine-foundation/quickstart.md).

For T038 use seeded classification and draft operations after T037. Compare indexed day/state totals with independent counts at two recorded sizes using 1, 2 and 8 PostgreSQL clients, shared versus separate purposes. Record server version, fixture sizes, warmup, sample count, throughput, median/p95 admission and lock wait, retries, query plans with buffers and final conservation. Review contention, scans and starvation before operational AI integration. Keep T072's full V14/V15 mixed-workload evidence separate from this benchmark.

## Manual operator walkthrough

Use two disposable mailboxes, active read/classification/reply-AI permissions as applicable, the authorized private Telegram chat and two test Workers for concurrency observations. In the protected owner terminal, use the authorized numeric actor/chat ID in `$actor` and disposable bot ID in `$botId`. Do not display the token. These commands exercise the planned CLI and delivered files:

```powershell
$refs = @('email-classification','email-reply-drafts','email-overdue-review','email-daily-summary')
foreach ($ref in $refs) {
    uv run --locked --no-env-file python -m eshopi_agent.workflow_admin import --actor $actor --chat $actor --bot $botId "workflows/$ref.yaml"
}
uv run --locked --no-env-file python -m eshopi_agent.workflow_admin allowance set --actor $actor --chat $actor --bot $botId --purpose classification --daily-limit 3
uv run --locked --no-env-file python -m eshopi_agent.workflow_admin allowance set --actor $actor --chat $actor --bot $botId --purpose automated_drafting --daily-limit 2
uv run --locked --no-env-file python -m eshopi_agent.workflow_admin allowance show --actor $actor --chat $actor --bot $botId
```

1. Record the imported revisions and use them in the [command examples](contract.md). Use a non-writer workflow such as daily summary to test valid, duplicate, unknown and out-of-range parameters. Confirm the valid preview directly and inspect `/workflow_status`. Reply twice directly to a schedule preview for this non-writer and compare the UUIDs. A new original command with identical settings can create a second instance. Pause any schedules used only for this check. Separately use a never-monitored account. Issue the independent read and classification permissions, enable reply AI, refresh a scoped source reference and revoke. Verify no fallback to another grant.
2. With the legacy monitor active on shop, try manual classification. Expect conflict either at preview or confirmation. Verify zero new classification runs or scan claims. Pause the legacy monitor via its existing confirmed controls and wait until the writer and scan lease are released or safely fenced. Verify no workflow schedule owns shop. Confirm a fresh manual classification there, then wait for its terminal state and release before scheduling.
3. Ensure any legacy writer on support is also paused and settled. Create classification schedules for shop and support, list their distinct UUIDs, and try manual shop classification again with its workflow schedule active. Expect the same denial and no scan, even between scheduled occurrences. Confirm `/workflow_pause schedule:<task-uuid>` for shop, wait for actual ownership release and verify support continues. Confirm a new manual shop run only after release. Wait for it to settle before explicitly rebinding shop by its UUID if needed.
4. Use seeded eligible mail to run all four definitions independently. For further manual classification first release any owning schedule as in step 3. Approve recurring draft consent, inspect drafts and give feedback. Resolve a message, observe both automation suppressions, add a later message and reopen the first. Verify zero outbound jobs from automation. Compare the summary schedule timezone with a manual override.
5. Use the small ceilings in a separate controlled run. Exhaust an allowance and inspect the day, notice, timings, usage and deferred work. Test restart while original notification authority remains valid. Separately pause or revoke after classification/draft result commit and before notice intent. Verify visible suppression, preserved result and zero new AI calls or stale result notices. Use controlled transport for an uncertain external delivery. After testing, pause the sync schedule, wait for its ownership to release and explicitly reauthorize the legacy writer on the same cursor.
6. Run UIDVALIDITY recovery **after** the core walkthrough, on a dedicated fixture with a fresh disposable mailbox and independent database schema if available. Force a namespace change with one writer. Verify review, denied cursor advance, old namespace holds and the [confirmed folder reset](contracts/email-operations.md#namespace-recovery) without a monitor. Reject stale confirmation, verify a matching authorized baseline exactly once and keep old holds. Repeat a second namespace mismatch before baseline in a separate trial. Do not reuse that held mailbox for successful classification checks. If no separate mailbox is available, make this the final scenario in the disposable run.
7. Record only safe run/schedule references, revision, scenario, expected/observed counts, outcome and time. Mark unavailable scenarios NOT RUN and record failures separately.

The [full acceptance matrix](verification.md) is authoritative for V1–V19. Live checks supplement controlled fault injection. Approval of this plan does not certify any of those results.
