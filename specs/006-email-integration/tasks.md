# Tasks: Email Integration

**Branch** `006-email-integration`

**Inputs** [Specification](spec.md), [plan](plan.md), [research](research.md), [data model](data-model.md), [contract](contracts/monitoring.md), and [validation guide](quickstart.md).

**Gate** Implementation authorized. Automated verification is complete.
See the [live smoke test record](quickstart.md#live-smoke-test-record) for outstanding manual checks.

## Format and Path Conventions

Each task has a sequential ID, exact repository-relative paths, and its explicit prerequisites.
`[P]` tasks may run together after their dependencies are complete. `[USn]` identifies a user story.
Tests in a story define expected behavior before the implementation tasks satisfy them.

## Phase 1 — Setup

- [X] T001 Verify the pinned uv/Python environment and establish the existing QA baseline, including the disposable PostgreSQL suite, using `README.md`, `pyproject.toml`, and `.github/workflows/quality.yml`. Record pre-existing reminder results before changes (delivery constraints, SC-003, SC-004).
- [X] T002 Prepare isolated two-account fixtures in `tests/fixtures/email_monitoring.py` for deterministic TLS/protocol outcomes, controlled clocks and identifiers, fake secrets and bodies, and independent PostgreSQL sessions. Reuse migration helpers from `tests/test_scheduled_repository.py` where practical. Do not depend on a live provider (depends on T001, FR-001, FR-005, FR-007, SC-002–SC-005).

## Phase 2 — Foundations

- [X] T003 Add PostgreSQL migration tests in `tests/test_email_migration.py` that seed revision 0002 with reminders, grants, cursors, receipts, and history, then verify upgrade preservation, invalid field combinations, one enabled monitor per account, account generation, and non-destructive downgrade safeguards. Verify database uniqueness for the stored endpoint/login tuple and credential reference, including concurrent insertions and collisions against disabled accounts (depends on T002, FR-001–FR-004, FR-006, FR-007, SC-001, SC-003, SC-004).
- [X] T004 Add provider-neutral task and grant types in `src/eshopi_agent/shared/tasks.py` and account, task and grant mappings in `src/eshopi_agent/shared/rows.py`. Use the [canonical fields](data-model.md#field-references) `email_accounts.id`, `email_accounts.alias`, `email_accounts.host`, `email_accounts.port`, `email_accounts.login`, `email_accounts.credential_ref`, `email_accounts.enabled`, `email_accounts.authorization_generation`, `tasks.task_type`, `tasks.email_account_id`, `tasks.reminder_text`, `tasks.state`, `delivery_grants.action`, `delivery_grants.email_account_id`, and `delivery_grants.account_generation` (depends on T003, FR-001–FR-004, SC-001, SC-004).
- [X] T005 Map durable mailbox progression and notification evidence in `src/eshopi_agent/shared/rows.py`. Use the [canonical fields](data-model.md#field-references) `mailbox_sync_state.task_id`, `mailbox_sync_state.account_id`, `mailbox_sync_state.mailbox`, `mailbox_sync_state.uidvalidity`, `mailbox_sync_state.scanned_through`, `mailbox_sync_state.revision`, `mailbox_sync_state.reset_uidvalidity`, `mailbox_sync_state.observed_uidvalidity`, `mail_notification_batches.id`, `mail_notification_batches.task_id`, `mail_notification_batches.account_id`, `mail_notification_batches.originating_occurrence_id`, `mail_notification_batches.uidvalidity`, `mail_notification_batches.scan_from`, `mail_notification_batches.scan_through`, `mail_notification_batches.message_count`, `mail_notification_batches.pending_uids`, `mail_notification_batches.status`, `mail_notification_batches.first_dispatch_at`, `mail_notification_batches.ready_at`, `mail_notification_batches.attempt_count`, and `mail_notification_batches.reason` (depends on T004, FR-006–FR-010, SC-002–SC-005).
- [X] T006 Extend execution history mappings in `src/eshopi_agent/shared/rows.py` using [canonical fields](data-model.md#field-references) `scheduled_occurrences.status`, `scheduled_occurrences.reason`, and `execution_attempts.batch_id`. Keep existing reminder status and attempt behavior while enabling batch attribution and no-send completion (depends on T005, FR-005, FR-007, FR-010, SC-002, SC-003).
- [X] T007 Implement `alembic/versions/0003_email_monitoring.py` against the [field mappings](data-model.md#field-references) cited in T004–T006. Preserve prior IDs and existing relations, install the new constraints and indexes including both [account uniqueness constraints](data-model.md#account-identity-and-credential-ownership), and verify `tests/test_email_migration.py` against revision 0002 and a fresh database (depends on T003–T006, FR-001–FR-004, FR-006, FR-007, FR-010, SC-001, SC-003, SC-004).

## Phase 3 — User Story 1: Authorize monitoring for a connected account (P1)

**Independent test** Provision two accounts and create, list, pause, resume, and delete either monitor with a mocked model and authorized Telegram updates. The other account retains its state.

### Tests

- [X] T008 [P] [US1] Specify protected operator provisioning, rotation, disable/re-enable generations, worker-only secret injection and redaction in `tests/test_email_accounts.py`, using the [account contract](contracts/monitoring.md#protected-account-setup). Reject the same account under a different alias, including host case, trailing dot and omitted default port, and reject credential reference reassignment, including different reference casing and disabled-account ownership. Verify zero mutation or IMAP calls on rejection (depends on T007, FR-001, FR-002, FR-004, SC-001, SC-004).
- [X] T009 [P] [US1] Specify natural-language alias and schedule selection, private same-chat preview, expiry, replay, ambiguous targets, denial paths, read-only listing, and truthful outcomes in `tests/test_email_monitor_bot.py` and `tests/test_task_confirmation.py` (depends on T007, FR-002–FR-004, SC-001, SC-004).
- [X] T010 [P] [US1] Specify two-account lifecycle isolation, concurrent duplicate activation, grant-generation invalidation, and replay receipts in `tests/test_email_lifecycle_repository.py`. Exercise held, disabled, stale and wrong-account states (depends on T007, FR-001, FR-003, FR-004, FR-006, SC-001, SC-004).

### Implementation

- [X] T011 [US1] Implement the protected account CLI and lifecycle in `src/eshopi_agent/worker/email_accounts.py`. Apply [account identity and credential ownership rules](data-model.md#account-identity-and-credential-ownership), including canonical keys and safe collision handling without IMAP calls. Keep the reference bound to the account when disabled. Increment generation on disable and preserve progress on same-identity credential rotation (depends on T007, T008, FR-001, FR-002, FR-004, SC-001, SC-004).
- [X] T012 [US1] Resolve enabled account aliases and persist typed monitor lifecycle changes, scoped grants, due cursors, and replay receipts in `src/eshopi_agent/bot/task_repository.py`. Translate collisions into safe denials. Use the approved lock order. Preserve live state on pause and cancel undelivered work on delete without erasing history (depends on T010, T011, FR-001, FR-003, FR-004, FR-006, FR-007, SC-001, SC-003, SC-004).
- [X] T013 [US1] Register monitor creation and reuse listing and lifecycle tools in `src/eshopi_agent/bot/task_tools.py`. Use existing schedule validation and accept only provisioned aliases as model-supplied mailbox selectors (depends on T009, T012, FR-002–FR-004, SC-001, SC-004).
- [X] T014 [US1] Bind exact account ID, account generation, read authority, notification scope, schedule and matching confirmation proof in `src/eshopi_agent/bot/task_confirmation.py` and `src/eshopi_agent/bot/task_management.py`. Reuse the direct reply flow in `src/eshopi_agent/bot/runtime.py`. Show saved state, authorization and safe hold reasons without implying execution (depends on T009, T012, T013, FR-002–FR-004, FR-010, SC-001, SC-004).
- [X] T015 [US1] Validate the operator and Telegram lifecycle tests in `tests/test_email_accounts.py`, `tests/test_email_monitor_bot.py`, and `tests/test_email_lifecycle_repository.py` with the existing reminder authorization and replay regressions (depends on T008–T014, FR-001–FR-004, FR-006, SC-001, SC-004).

## Phase 4 — User Story 2: Receive new-mail notifications without duplicate alerts (P1)

**Independent test** Seed both inboxes, establish a baseline, add two messages each, then run workers with polling and model access unavailable. Verify account-specific counts, no extra sends, and unchanged flags across restart.

### Tests

- [X] T016 [P] [US2] Specify direct verified TLS, EXAMINE, UID-only finite ranges, sparse windows, valid empty responses, invalid/oversized frames, and unchanged flags in `tests/test_email_imap.py` (depends on T002, T007, FR-002, FR-005, FR-006, FR-008, FR-009, SC-002, SC-004, SC-005).
- [X] T017 [P] [US2] Specify PostgreSQL baseline boundary races, claim and generation fencing, atomic cursor-plus-batch commits, rollback and lost-commit reconciliation, account isolation, and no duplicates across overlapping workers in `tests/test_email_monitor_repository.py` (depends on T007, T012, FR-004, FR-006, FR-007, FR-009, FR-010, SC-002–SC-005).
- [X] T018 [P] [US2] Specify independent worker dispatch, a typed message-reference boundary, batch priority, count-only notifications, no Telegram attempt on baseline or empty checks, and no mail text, credentials, or model calls in `tests/test_email_worker.py`. Use two distinct credential sentinels to verify each is resolved only for its authorized account and a mismatched account request makes no IMAP call (depends on T007, FR-002, FR-004, FR-005, FR-008, FR-010, SC-002, SC-004).

### Implementation

- [X] T019 [US2] Implement read-only IMAP adapter and bounded child execution in `src/eshopi_agent/worker/email_imap.py`. Resolve and use only the authorized account's bound secret and endpoint. Use the approved window and read deadline, send credentials via private stdin without extra inherited secrets, constrain response bytes, and reap a timed-out child before releasing its slot (depends on T011, T016, FR-002, FR-004, FR-005, FR-008, FR-009, SC-002, SC-004, SC-005).
- [X] T020 [US2] Implement read authorization, durable cursor/batch preparation and result fencing in `src/eshopi_agent/worker/email_repository.py` and integrate with `src/eshopi_agent/worker/repository.py`. Reconcile cursor, batch and claim after uncertain database commits. Complete baseline and empty results without a send attempt (depends on T007, T017, FR-004–FR-007, FR-009, FR-010, SC-002–SC-005).
- [X] T021 [US2] Implement the email handler in `src/eshopi_agent/worker/email_monitor.py` and integrate its optional read stage with the handler registry in `src/eshopi_agent/worker/execution.py` and runtime in `src/eshopi_agent/worker/runtime.py`. Keep IMAP-specific logic and typed discovery references out of scheduling and keep model and bot imports out of the worker (depends on T018–T020, FR-004–FR-006, FR-008, FR-009, SC-002, SC-004, SC-005).
- [X] T022 [US2] Render immutable alias-and-count notices in `src/eshopi_agent/worker/email_monitor.py` and authorize and settle batch dispatch in `src/eshopi_agent/worker/repository.py` and `src/eshopi_agent/worker/email_repository.py`. Reuse `src/eshopi_agent/worker/telegram_delivery.py`, require exact durable intent, and settle the batch, attempt, and occurrence atomically. Use a pending batch before scanning another window (depends on T017, T018, T020, T021, FR-004, FR-006–FR-010, SC-002–SC-004).
- [X] T023 [US2] Exercise interval, daily, and weekly monitors using deterministic clock coverage in `tests/test_scheduling.py`, `tests/test_email_worker.py`, and `tests/test_email_monitor_repository.py`. Verify two-account baseline/count behavior, duplicates, pending state, and preserved reminder scheduling (depends on T016–T022, FR-001, FR-003, FR-005–FR-010, SC-002, SC-003, SC-005).

## Phase 5 — User Story 3: Recover visibly from a mailbox or delivery failure (P2)

**Independent test** Inject IMAP outages, account disable, untrusted TLS, mailbox reset, and ambiguous Telegram delivery while an unaffected account continues to alert. Verify only confirmed recovery actions reactivate held work.

### Tests

- [X] T024 [P] [US3] Extend `tests/test_email_imap.py` and `tests/test_email_worker.py` with a hanging or slow provider, shutdown/reap, bounded sparse windows, deterministic transient versus terminal failures, healthy-account progress, and sanitized reason codes (depends on T023, FR-002, FR-005, FR-006, FR-009, FR-010, SC-003–SC-005).
- [X] T025 [P] [US3] Extend `tests/test_email_monitor_repository.py` with read-lease expiry, revocation between read and send, retry budget across pause/resume, expired dispatch intent, crash before and after acknowledgment, stale finalizers and old-generation evidence. Verify zero replay of unresolved batches and valid reauthorization after mailbox reset (depends on T023, FR-004, FR-006, FR-007, FR-009, FR-010, SC-003–SC-005).

### Implementation

- [X] T026 [US3] Implement read failure classification, expiry recovery, and account/namespace holds in `src/eshopi_agent/worker/email_imap.py`, `src/eshopi_agent/worker/email_monitor.py`, and `src/eshopi_agent/worker/email_repository.py`. Preserve the cursor on failure and use the next due check for temporary IMAP retry (depends on T024, T025, FR-005, FR-006, FR-009, FR-010, SC-003–SC-005).
- [X] T027 [US3] Implement explicit reset consent tied to the observed replacement namespace and fresh account scope in `src/eshopi_agent/bot/task_repository.py`, `src/eshopi_agent/bot/task_confirmation.py`, and `src/eshopi_agent/bot/task_management.py`. Fence replacement activation until in-flight sends settle or enter review. Explain whether resume retains progress, authorizes a new baseline, or excludes an unresolved batch (depends on T014, T025, T026, FR-003, FR-004, FR-006, FR-010, SC-001, SC-003–SC-005).
- [X] T028 [US3] Complete batch retry and uncertain-send handling in `src/eshopi_agent/worker/repository.py` and `src/eshopi_agent/worker/email_repository.py`. Enforce the original attempt cap and deadline across occurrences. Keep eligible, provably unsent work on pause and retire terminal or unresolved batches with safe outcomes. Preserve original evidence without changing replacement grants (depends on T022, T025–T027, FR-004, FR-006, FR-007, FR-009, FR-010, SC-003–SC-005).
- [X] T029 [US3] Add correlated categorical read/dispatch and recovery diagnostics to `src/eshopi_agent/worker/email_monitor.py`, `src/eshopi_agent/worker/email_repository.py`, and `src/eshopi_agent/worker/runtime.py`. Verify redaction and no retained message content with seeded tests in `tests/test_email_worker.py` (depends on T024, T026, T028, FR-002, FR-008, FR-010, SC-004, SC-005).
- [X] T030 [US3] Run the recovery and consent regressions from `tests/test_email_imap.py`, `tests/test_email_monitor_repository.py`, `tests/test_email_monitor_bot.py`, and `tests/test_email_worker.py`, including operator-visible holds and no historical alert after authorized namespace reset (depends on T024–T029, FR-003–FR-010, SC-003–SC-005).

## Phase 6 — Polish and cross-cutting checks

- [X] T031 [P] Update `README.md`, `docs/architecture.md`, and `docs/product-vision.md` for protected multi-account setup and independent bot and worker commands. Keep future AI classification separately scoped and preserve the package boundaries (depends on T030, FR-001–FR-005, FR-008, SC-001, SC-002, SC-004).
- [X] T032 [P] Verify the examples and prepare a runnable two-account manual smoke walkthrough in `specs/006-email-integration/quickstart.md` and clarify the operator and Telegram interfaces in `specs/006-email-integration/contracts/monitoring.md`. Stage both messages after baseline and before the next scan. Observe at least one full configured interval after pause and mail arrival, with a healthy alert on the other account and no new dispatch on the paused account. Leave cases pending unless the operator confirms them (depends on T030, FR-001–FR-010, SC-001–SC-005).
- [X] T033 [P] Audit dependency isolation and credential/contents exposure across `src/eshopi_agent/bot/runtime.py`, `src/eshopi_agent/worker/runtime.py`, `src/eshopi_agent/worker/email_imap.py`, and `src/eshopi_agent/shared/rows.py`. Extend `tests/test_packaging.py` if needed to catch package-crossing imports. Verify future AI can use references without adding a classifier or message store (depends on T030, FR-002, FR-004, FR-005, FR-008, FR-010, SC-002, SC-004).
- [X] T034 Run all pinned gates in `README.md` and `.github/workflows/quality.yml`, including default and PostgreSQL suites, migration coverage and the existing reminder regressions. Record exact automated results and pending manual checks in `specs/006-email-integration/quickstart.md` (depends on T031–T033, FR-001–FR-010, SC-001–SC-005).

## Dependencies and Execution Order

| Phase | Depends on | Checkpoint |
| --- | --- | --- |
| Setup | Implementation authorization | Known baseline and reproducible isolated fixtures |
| Foundations | Setup | Upgrade and schema invariants hold |
| US1 | Foundations | Two independently managed and confirmed monitors |
| US2 | US1 | Read-only and durable new-mail notifications |
| US3 | US2 | Verified authorization, retry, and recovery under failure |
| Polish and QA | US3 | Review evidence with pending live checks identified |

US2 can be exercised with confirmed account definitions seeded by the US1 fixture.
US3 uses the same fixture and deterministic failures without a live mailbox.

## Parallel Examples

- US1 can run T008, T009, and T010 together after T007.
- US2 can run T016, T017, and T018 together after T012.
- US3 can run T024 and T025 together after T023.
- T031–T033 can run together after T030. T034 starts after their evidence is ready.

## Implementation Strategy

First prove the lifecycle and grants in US1. US2 is the first usable monitoring slice.
Complete US3 before calling Feature 006 ready since recovery and revocation are release
requirements. Keep postponed classification, mailbox writes, and provider-specific OAuth
outside these increments.
