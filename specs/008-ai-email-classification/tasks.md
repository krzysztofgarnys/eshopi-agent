# Tasks: AI Email Classification

**Branch** 008-ai-email-classification

**Approval** Implementation approved and completed. Live smoke testing, the model pilot and human review remain pending.

**Inputs** [Specification](spec.md), [plan](plan.md), [research](research.md),
[data model](data-model.md), [contracts](contracts/classification.md), and
[validation guide](quickstart.md).

Tasks marked [P] can run alongside other ready tasks once their dependencies are complete.
Write story-level regression tests before the corresponding implementation.

## Phase 1 - Setup

- [x] T001 Run and record the locked baseline from `README.md` and `.github/workflows/quality.yml`, including existing email-monitor and database-role tests (FR-002, FR-009, SC-002).
- [x] T002 Extend `tests/fixtures/email_monitoring.py` with synthetic messages, fake provider calls and disposable restricted-role fixtures that can control claim clocks and capture sanitized evidence (depends on T001, FR-009, SC-001–SC-006).

## Phase 2 - Foundation

- [x] T003 Add PostgreSQL downgrade, baseline migration and grants regressions in `tests/test_email_classification_schema.py` and `tests/test_credential_permissions.py`. Check pre-existing count-only grant semantics, unique message scope, summary constraints and denial of outcome and summary reads to the bot and credential operator (depends on T002, FR-001, FR-002, FR-006, SC-002, SC-004, SC-006).
- [x] T004 Implement the durable mappings in `src/eshopi_agent/shared/rows.py` and additive migration in `alembic/versions/0006_email_classification.py`. Implement these exact [existing-record fields](data-model.md#existing-records): `reminder_delivery_grants.action`, `mail_notification_batches.classification_grant_id`. Implement these exact [outcome fields](data-model.md#classification-work-and-outcome): `email_classifications.task_id`, `email_classifications.account_id`, `email_classifications.uidvalidity`, `email_classifications.uid`, `email_classifications.batch_id`, `email_classifications.status`, `email_classifications.category`, `email_classifications.reason`, `email_classifications.summary`, `email_classifications.summary_expires_at`, `email_classifications.attempt_count`, `email_classifications.first_attempt_at`, `email_classifications.ready_at`, `email_classifications.attempt_token`, and `email_classifications.finished_at`. Verify upgrades preserve Feature 007 data (depends on T003, FR-001, FR-006–FR-008, SC-002, SC-004, SC-006).
- [x] T005 Extend `docs/credential-store-grants.sql` and the Feature 008 migration in `alembic/versions/0006_email_classification.py` so existing and fresh split-role deployments have equivalent privileges. Limit outcome reads and writes to the worker plus administrators. Keep bot access limited to existing metadata and batch cancellation (depends on T004, FR-002, FR-005, FR-006, SC-002, SC-003).

## Phase 3 - User Story 1 (P1) - Authorize and receive classified email alerts

**Independent test.** On two monitors, opt in only one. Use a boundary-faithful fake classifier
and synthetic mail to verify four saved categories, two saved summaries, the correct private
alert and unchanged count-only behavior on the other monitor.

- [x] T006 [P] [US1] Test the enable, disable and resume previews in `tests/test_email_monitor_bot.py`, including plain questions, wrong or stale grant, wrong account or chat, ambiguous alias and replay. Confirm the preview discloses model processing and which summaries are sent (depends on T005, FR-001, FR-002, FR-007, SC-001, SC-002).
- [x] T007 [P] [US1] Add PostgreSQL scenarios for unchanged count-only monitors, two-account scope, fresh baseline and activation blocked by an outstanding count-only batch in `tests/test_email_classification_repository.py`. Test sparse windows and a window with more than five matches, proving the cursor never skips an unqueued UID (depends on T005, FR-001, FR-002, FR-006–FR-008, SC-001, SC-002, SC-004).
- [x] T008 [P] [US1] Test saved categories, exactly two eligible AI-labelled summaries, omitted-summary counts and destination binding with fake adapters in `tests/test_email_classification_alerts.py` (depends on T005, FR-003, FR-006, FR-007, SC-001, SC-003).
- [x] T009 [US1] Add typed grant actions in `src/eshopi_agent/shared/tasks.py` and scoped confirmed enable/disable operations in `src/eshopi_agent/bot/task_tools.py`, `src/eshopi_agent/bot/task_management.py` and `src/eshopi_agent/bot/task_repository.py`. Fence stale grants, preserve the saved cursor, block activation while a count-only batch is unsettled and reuse existing count-only resume behavior. Keep the bot blind to outcome data (depends on T006, T007, FR-001, FR-002, SC-001, SC-002).
- [x] T010 [US1] In `src/eshopi_agent/worker/email_repository.py` and `src/eshopi_agent/worker/email_imap.py`, persist classification work atomically with bounded discovery progress and the original grant. Preserve the count-only window and baseline, stop cursor advancement at the fifth match when capped, and cover sparse and empty windows (depends on T007, T009, FR-002, FR-006, FR-008, SC-001, SC-002, SC-004).
- [x] T011 [US1] Add the worker classification workflow and injectable reader/classifier boundary in `src/eshopi_agent/worker/email_classification.py` and `src/eshopi_agent/worker/repository.py`. Process only claimed work under the exact grant, write validated outcomes before notification eligibility and provide a safe unavailable result when required configuration is absent (depends on T008, T010, FR-002, FR-003, FR-006, FR-007, SC-001, SC-002, SC-004).
- [x] T012 [US1] Reuse Telegram send intents and the private grant destination in `src/eshopi_agent/worker/email_repository.py` and `src/eshopi_agent/worker/email_monitor.py`. Render app-authored counts and eligible AI-labelled summaries from persisted terminal outcomes. Keep one plain-text message within 2,000 characters with previews disabled, withholding unsafe or expired text (depends on T008, T011, FR-004, FR-007, FR-008, SC-001, SC-003, SC-004, SC-006).

## Phase 4 - User Story 2 (P1) - Keep model and message content within scope

**Independent test.** Feed adversarial and oversized MIME fixtures and fake model outputs
through worker boundaries. Assert the exact permitted model payload, abstention and output
limits, then verify private Telegram rendering contains only allowed text.

- [x] T013 [P] [US2] Test exact UID, UIDVALIDITY, section and offset checks, unchanged read flags, inline plain-text selection, malformed MIME, oversize literals, invalid decode and attachment avoidance in `tests/test_email_imap_content.py` (depends on T005, FR-002, FR-004, FR-005, FR-008, SC-002, SC-003).
- [x] T014 [P] [US2] Test the worker provider and summary contracts in `tests/test_openai_email_classification.py`. Assert only permitted subject/body fields, absent tools/history, request and output budgets, provider refusal handling, strict result schema, and summary omission for copied or prohibited content (depends on T005, FR-003–FR-005, FR-007–FR-009, SC-003, SC-005).
- [x] T015 [US2] Implement read-only exact-UID section fetching in `src/eshopi_agent/worker/email_imap.py`. Bound literals before allocation, cumulative response, subprocess stdout and deadline. Exclude attachments and remote content, verify namespace and UID, and return a safe categorized outcome for unsupported content (depends on T010, T013, FR-002, FR-004, FR-005, FR-008, SC-002, SC-003).
- [x] T016 [US2] Implement the minimized stateless provider request in `src/eshopi_agent/worker/openai_email_classification.py`. Limit subject and body by the approved plan, strip separable quoted history and signatures, exclude recognizable protected material, and abstain if a safe payload cannot be prepared. Send no mailbox identity or conversation context, use strict structured output, use `store=False`, cap output at 256 tokens and disable SDK retries (depends on T014, FR-003–FR-005, FR-008, SC-003, SC-005).
- [x] T017 [US2] Independently validate model output in `src/eshopi_agent/worker/email_classification.py`. Apply category precedence through the classifier instructions, validate category and eligible summary separately, reject recognizable raw excerpts or unsafe text, and keep a valid category when a summary is withheld. Use safe reasons in logs and history (depends on T011, T014, T016, FR-003–FR-005, FR-007, SC-001, SC-003, SC-005).
- [x] T018 [US2] Wire explicit opt-in and worker-only classifier configuration in `src/eshopi_agent/bot/runtime.py` and `src/eshopi_agent/worker/runtime.py`. Gate content processing on the approved configuration, keep keys in the worker, enforce the per-claim request count and remaining-time budget at runtime, and leave revocation available if feature configuration is missing (depends on T009, T012, T015, T016, T017, FR-001, FR-002, FR-005, FR-008, SC-001–SC-003).

## Phase 5 - User Story 3 (P2) - Recover scheduled triage after an interruption

**Independent test.** Restart at each durable boundary in PostgreSQL fixtures. Assert no duplicate
outcomes or alerts, no automatic replay of ambiguous external operations, scope rechecks
after revocation, and expiry that preserves deduplication.

- [x] T019 [P] [US3] Test concurrent claims, failed commits, restarts before and after submission intent, late provider responses, grant replacement during each external step and unknown Telegram delivery in `tests/test_email_classification_recovery.py` (depends on T018, FR-002, FR-006–FR-009, SC-002, SC-004).
- [x] T020 [P] [US3] Add bounded-work and retention tests in `tests/test_email_classification_limits.py` and `tests/test_email_classification_retention.py`. Verify no more than five model requests per claim, eight seconds per request, the 25-second content deadline, persisted retry counters, mixed backlog fairness, one terminal outcome per message, and the 30-day expiry boundary without reclassification (depends on T018, FR-005–FR-009, SC-003, SC-004, SC-006).
- [x] T021 [US3] Fence claim ownership, grant and attempt token in `src/eshopi_agent/worker/email_classification.py` and `src/eshopi_agent/worker/repository.py`. Commit model submission intent before transport and record observed dispositions. Hold ambiguous submissions from automatic replay and retry only confirmed transient non-acceptance within three attempts and ten minutes (depends on T019, T020, FR-002, FR-006, FR-008, SC-002, SC-004).
- [x] T022 [US3] Recover pending work via the existing occurrence retry transition in `src/eshopi_agent/worker/email_repository.py` and `src/eshopi_agent/worker/repository.py`. Carry eligible pending batches across superseded occurrences under the same grant, fence revocation and namespace changes, and use existing Telegram hold behavior for uncertain sends. Never deliver work under a replacement grant (depends on T019, T021, FR-002, FR-006–FR-008, SC-002, SC-004).
- [x] T023 [US3] Implement bounded expiry and effective expiry checks in `src/eshopi_agent/worker/email_classification.py`, `src/eshopi_agent/worker/email_repository.py` and `src/eshopi_agent/worker/runtime.py`. Null expired text, preserve metadata, and exclude expired summaries from retry rendering even if maintenance is delayed (depends on T020, T022, FR-005–FR-008, SC-004, SC-006).

## Phase 6 - Review and verification

- [x] T024 [P] Update `README.md`, `.env.example`, `docs/architecture.md` and `specs/008-ai-email-classification/quickstart.md` with exact setup, split-role migration, provider approval, scope, limits, retention, authorized pilot instructions and pending live checks. Explain separate provider, backup and Telegram retention (depends on T023, FR-001, FR-002, FR-005, FR-007–FR-009, SC-001–SC-003, SC-005, SC-006).
- [x] T025 [P] Prepare a labelled synthetic evaluation set and deterministic checks in `tests/test_email_classification_evaluation.py` for the separate, authorized pilot with the configured model (depends on T023, FR-003, FR-004, FR-009, SC-001, SC-003, SC-005).
- [x] T026 Review raw content paths, model input/output isolation, scope rechecks, retention and logs across `src/eshopi_agent/worker/email_classification.py`, `src/eshopi_agent/worker/openai_email_classification.py` and `docs/credential-store-grants.sql`. Verify redacted diagnostics and no real content or secrets in test artifacts (depends on T024, T025, FR-002, FR-004–FR-009, SC-002–SC-006).
- [x] T027 Run the complete locked QA and PostgreSQL suites from `README.md` and `.github/workflows/quality.yml`. Record exercised scenarios, exact results and unperformed live checks in `specs/008-ai-email-classification/quickstart.md` (depends on T026, FR-001–FR-009, SC-001–SC-006).

## Dependencies and execution order

Setup and foundation precede the story increments. US1 establishes the workflow against fake
boundaries. US2 supplies the safe production adapters and feature flag. US3 completes recovery
and retention. Deploying classification requires all three stories and the final privacy review.

- After foundation, the independent US1 tests T006–T008 and US2 boundary tests T013–T014 can
  be written in parallel.
- After production wiring, the independent US3 test groups T019 and T020 can run in parallel.
- Documentation and evaluation fixture work can begin together after T023.

## Implementation strategy

Prove the two-account contract with synthetic inputs, then add safe IMAP and model integration,
then verify recovery, expiry and delivery under load. Keep the complete Feature 006 and 007
regression suites in every release gate.
