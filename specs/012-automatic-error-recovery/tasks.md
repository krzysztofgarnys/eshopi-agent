# Tasks — Automatic Error Recovery and Retry

**Inputs** [Specification](spec.md), [plan](plan.md), [research](research.md), [data model](data-model.md), [recovery contract](contracts/recovery.md) and [verification guide](quickstart.md).

## Phase 1 — Setup

- [x] T001 Confirm the feature branch, current Alembic head and the pinned QA baseline using `README.md`, `pyproject.toml`, `uv.lock` and `.github/workflows/quality.yml`. Use a disposable PostgreSQL database. Record baseline failures if any. (FR-009)

## Phase 2 — Foundation

- [x] T002 [P] Add the pure capped exponential delay policy in `src/eshopi_agent/worker/retry_policy.py` and deterministic tests in `tests/test_retry_policy.py`. Cover the approved starting delay, jitter range, cap, large counters, provider floors and retry deadlines. Keep existing SMTP and Telegram retry policies independent. (FR-003, FR-008, FR-009)
- [x] T003 Add the model and additive migration in `src/eshopi_agent/shared/rows.py` and `alembic/versions/0010_email_recovery.py`. Implement every [episode constraint](data-model.md#recoveryepisode) on `RecoveryEpisode.id`, `RecoveryEpisode.occurrence_id`, `RecoveryEpisode.task_id`, `RecoveryEpisode.account_id`, `RecoveryEpisode.grant_id`, `RecoveryEpisode.account_generation`, `RecoveryEpisode.actor_id`, `RecoveryEpisode.bot_id`, `RecoveryEpisode.chat_id`, `RecoveryEpisode.operation`, `RecoveryEpisode.state`, `RecoveryEpisode.safe_reason`, `RecoveryEpisode.failure_count`, `RecoveryEpisode.retry_count`, `RecoveryEpisode.first_failed_at`, `RecoveryEpisode.last_failed_at`, `RecoveryEpisode.next_retry_at`, `RecoveryEpisode.recovered_at`, `RecoveryEpisode.closed_at`, `RecoveryEpisode.claim_token` and `RecoveryEpisode.lease_until`. Leave existing tasks and holds untouched. (FR-004, FR-006)
- [x] T004 Implement transactional episode creation, eligibility, scope checks, counters and settlement in `src/eshopi_agent/worker/email_recovery_repository.py`. Reuse database time and claim fencing, and close invalidated episodes in bounded maintenance. Add narrow role grants in `docs/credential-store-grants.sql` and assertions in `tests/test_credential_permissions.py`. (FR-004, FR-006, FR-009)

## Phase 3 — User Story 1 — Inbox monitoring recovers on its own

**Independent test**. Fail one IMAP fixture, restart during retry wait, keep the second monitor active, and restore the first mailbox after its original slot is stale.

- [x] T005 [US1] Wire typed IMAP temporary failures to the existing claim and `retry_wait` transition in `src/eshopi_agent/worker/email_repository.py` and `src/eshopi_agent/worker/repository.py`. Persist [retry readiness](data-model.md#existing-records) in `OccurrenceRow.ready_at` alongside the episode, enforce counted retry admission, and keep permanent/namespace holds and cursor state. (FR-001–FR-004, FR-006)
- [x] T006 [US1] Commit validated recovered snapshots through the existing cursor and batch code in `src/eshopi_agent/worker/email_repository.py`. Set [schedule recovery](data-model.md#existing-records) in `TaskRow.next_due_at` using the anchored schedule helper in `src/eshopi_agent/shared/scheduling.py`. Keep first-send eligibility for the exact recovered occurrence's batch through the existing permit, dedupe and uncertain-send checks. (FR-005, FR-008)
- [x] T007 [US1] Add PostgreSQL coverage in `tests/test_email_recovery_repository.py` for pre-due restart, cap, prolonged-outage recovery, competing claimants, unchanged cursor on failure, two-mailbox isolation and one delivered count after the old slot is stale. Cover empty reads, interval and calendar schedule restoration, permanent holds and namespace changes. (FR-001–FR-006, FR-009, SC-001, SC-002, SC-004)

## Phase 4 — User Story 2 — Classification recovers independently

**Independent test**. Induce verified transient rejection and uncertain submission in separate items, allow count-only delivery during the outage, and allow only eligible work to recover.

- [x] T008 [P] [US2] Update provider outcome mapping and safe retry minimum in `src/eshopi_agent/worker/openai_email_classification.py` and `src/eshopi_agent/worker/email_classification.py`. Add tests in `tests/test_email_classification_evaluation.py` for transient non-acceptance, auth/configuration rejection, invalid content and uncertain post-intent outcomes. (FR-001, FR-003, FR-008, FR-009)
- [x] T009 [US2] Integrate classification backoff, permanent binding stop even on the first failure, and count-only fallback in `src/eshopi_agent/worker/email_repository.py` and `src/eshopi_agent/worker/email_work_repository.py`. Keep existing [batch and work constraints](data-model.md#existing-records) on `MailBatchRow.status`, `EmailClassificationRow.status`, `EmailClassificationRow.attempt_token` and `EmailClassificationRow.ready_at`. Allow eligible deferred work from a delivered count batch during recovery and under the existing claim budget after recovery. Preserve expiry/attempt limits and healthy combined notices. The episode owns outage timing. (FR-001–FR-006, FR-008)
- [x] T010 [US2] Run at most one due classification recovery claim per Worker iteration in `src/eshopi_agent/worker/runtime.py` and `src/eshopi_agent/worker/repository.py`. Reuse bounded preparation and network budgets. Check task, grant, account generation, namespace and lease before model intent and settlement. Settle expired in-flight intents as uncertain, and make no provider request if no eligible item exists. (FR-002–FR-006, FR-008)
- [x] T011 [US2] Add restart, retry floor, expiry, no-eligible-item, mixed backlog and competing-claim coverage in `tests/test_email_classification_recovery.py`. Verify counts during the outage, permanent binding stop, successful return to combined classification, no repeat of the delivered count, and zero replay of uncertain submissions or namespace-invalid work. (FR-001–FR-006, FR-008–FR-009, SC-001, SC-002, SC-004)

## Phase 5 — User Story 3 — Operator notices and control

**Independent test**. Observe one ongoing notice and one recovery notice across restart, then exercise scope invalidation and ambiguous Telegram separately.

- [x] T012 [US3] Extend [notice constraints](data-model.md#existing-records) for `ResultNotificationRow.source_kind`, `ResultNotificationRow.source_id` and `ResultNotificationRow.state` in `src/eshopi_agent/shared/conversational_replies.py` and `alembic/versions/0010_email_recovery.py`. Enroll notices transactionally with episode transitions via `src/eshopi_agent/worker/email_recovery_repository.py`. Reuse source uniqueness, narrow Worker enrollment grants in `docs/credential-store-grants.sql`, and the existing Telegram dispatch fence. (FR-004, FR-006, FR-007)
- [x] T013 [US3] Add scoped readiness and plain rendering in `src/eshopi_agent/bot/result_notification_repository.py` and `src/eshopi_agent/bot/result_notifications.py`. Gate success on confirmed ongoing delivery and suppress stale, failed, uncertain and revoked notices. Enable the existing loop for persistent monitoring in `src/eshopi_agent/bot/runtime.py`; keep reply notice consumption governed by its existing setting and allow plain notices without a conversational view. (FR-006–FR-008)
- [x] T014 [US3] Add PostgreSQL coverage in `tests/test_result_notification_repository.py` and `tests/test_email_recovery_repository.py` for threshold enrollment, one delivery per notice across restart/competing workers, in-flight disposition, authorization loss before dispatch or settlement, pause/resume, deletion, account generation replacement, and new episodes after normal recovery. Assert safe text and restricted role access. (FR-004, FR-006–FR-009, SC-003, SC-004)

## Phase 6 — Verification and documentation

- [x] T015 [P] Document semantics, safe outcomes and the operator recovery path in `README.md` and `docs/current-functionality.md`. Verify the runnable E2E procedure in `specs/012-automatic-error-recovery/quickstart.md` against the implemented commands and schema. Leave live checks pending until observed. (FR-005–FR-009)
- [x] T016 Run full locked QA, PostgreSQL migration/role checks and existing SMTP, Telegram and Feature 011 regressions. Review the diff for scope, secrets and safe metadata. Record automated results and observed live results in `specs/012-automatic-error-recovery/quickstart.md`. (FR-008–FR-009, SC-001–SC-004)
- [x] T017 Settle unexpected classifier exceptions as uncertain at the provider-call boundary. Verify that the Worker continues monitoring, leaves uncertain submissions terminal, and preserves cancellation and graceful shutdown. (FR-001–FR-002, FR-008–FR-009)

## Dependencies and delivery

T001 comes first. T002 and T003 can run independently. T004 follows the foundation. Validate US1 after T007 using Worker fixtures before adding the independent classification path. T008 can run beside the US1 integration work since it edits provider and classification outcome files. T009 and T010 share repositories with US1 and follow it. US3 follows the settled episode behavior in US1 and US2; its Bot work follows the source-kind constraints. T015 can proceed alongside final verification preparation; T016 requires all implementation and test tasks.
