---
description: "Dependency-ordered implementation tasks for SMTP email sending"
---

# Tasks: SMTP Email Sending

**Input** — [Approved specification](spec.md), [approved plan](plan.md), [research](research.md),
[data model](data-model.md), [contracts](contracts/smtp-email-sending.md) and [validation guide](quickstart.md).

**Implementation gate** — Human approval granted for Feature 009, including the explicit shared replacement command.

## Format: `[ID] [P?] [Story] Description`

[P] marks tasks whose files and declared prerequisites allow parallel work. Within each
story, write the regression tests before the corresponding implementation and verify the
failure where the test can run against the pre-feature code.

## Phase 1: Setup

- [X] T001 Confirm the Feature 009 branch and pinned toolchain from `pyproject.toml` and `.github/workflows/quality.yml`. Run and record the existing locked QA baseline with the disposable PostgreSQL database from `docs/e2e-test-plan.md` before editing the application. (FR-012, SC-005)

## Phase 2: Foundational persistence and permissions

- [X] T002 Add migration and role integration coverage in `tests/test_outbound_email_schema.py` using `tests/fixtures/email_monitoring.py`. Cover additive upgrade from `0006_email_classification`, existing IMAP envelopes, one profile per account, one job per receipt, one DATA permit across attempts, and separate payload privileges. (FR-001, FR-003, FR-008, FR-011, SC-002, SC-003)
- [X] T003 Add the shared outbound types, statuses, and sender identity in `src/eshopi_agent/shared/outbound_email.py`. Define the approved request separately from its temporary payload and metadata status projection using the contract. (FR-005, FR-006, FR-009, FR-011, FR-013)
- [X] T004 Implement profile mapping and migration in `src/eshopi_agent/shared/rows.py` and `alembic/versions/0007_smtp_email_sending.py`. Use [sender profile definitions](data-model.md#sender-profile-and-reusable-credentials) for `email_smtp_profiles.account_id`, host, port, TLS mode, From address, protected SMTP login, credential mode, enabled flag and profile revision. Retain the same section's `credential_records.integration` and `credential_records.account_id` composite identity, envelope version, revision and ciphertext model. Add no SMTP credentials for existing accounts. (FR-001, FR-003, FR-004, SC-002, SC-005)
- [X] T005 Implement job, payload and attempt mappings and constraints in the same `src/eshopi_agent/shared/rows.py` and `alembic/versions/0007_smtp_email_sending.py` migration. Implement the [outbound job definitions](data-model.md#outbound-job-records) for `outbound_email_jobs` UUID, original receipt key, actor/chat/bot IDs, account ID, approved account generation, SMTP profile and credential revisions, state, safe reason, lifecycle timestamps, claim token and lease. Implement that section's `outbound_email_payloads` job UUID and exact From, To, subject and body fields, and `outbound_email_attempts` job UUID, attempt number, claim identity, phase, timestamps, permit timestamp and sanitized result. Add eligibility, lease and unique permit indexes. (FR-006–FR-009, FR-011, FR-013, SC-003, SC-004, SC-006)
- [X] T006 Define narrow privileges in `docs/credential-store-grants.sql` and validate them with `tests/test_outbound_email_schema.py` and `tests/test_credential_permissions.py`. Grant the bot only sender/status metadata reads and approved enqueue inserts. Keep the revision metadata available without credential-table access and reapply the [role matrix](data-model.md#role-access). Test direct denies for SMTP login, ciphertext, keys, payload reads, attempt reads, and SMTP configuration writes as Bot, as well as payload denial as Credential Operator. (FR-001, FR-002, FR-011, FR-013, SC-002, SC-006)

## Phase 3: User Story 1 — Review and queue a user-written email (P1)

**Independent test** — With a pre-provisioned fixture profile and no SMTP connection, submit a
multiline Telegram request. Compare the signed preview with the original and assert one
durable job only after direct confirmation. The end-to-end send is validated after US3.

- [X] T007 [P] [US1] Add tool contract and exact-body parsing tests in `tests/test_smtp_email_tools.py`. Cover local body extraction, input controls, raw content boundaries, ASCII mailbox validation, recipient count/duplicates, missing or guessed fields, and overlong previews. (FR-005, FR-006, FR-010, FR-011, SC-001)
- [X] T008 [P] [US1] Add Telegram confirmation and queue response tests in `tests/test_smtp_email_bot.py`. Exercise wrong actor/chat/bot, forwarded or altered previews, expiry, replay, and the difference between confirmed durable queueing and an unverifiable commit. (FR-006–FR-009, FR-011, SC-001, SC-003)
- [X] T009 [P] [US1] Add PostgreSQL enqueue tests in `tests/test_outbound_email_queue.py`. Exercise concurrent duplicate confirmation, changed sender revision or revoked account, verified lost commit, and distinct approvals for identical content. (FR-006–FR-008, SC-003, SC-004)
- [X] T010 [US1] Implement outbound preamble and literal field validation in `src/eshopi_agent/bot/smtp_email_tools.py` and register `send_email` in `src/eshopi_agent/bot/task_tools.py`. Extract the body directly from the incoming message before inference for the supported send form. Preserve exact reviewed recipients, text and case-sensitive content. Treat pasted content as data and do not infer missing values. (FR-005, FR-006, FR-010, FR-011)
- [X] T011 [US1] Extend `src/eshopi_agent/bot/task_confirmation.py` and `src/eshopi_agent/bot/task_management.py` with a readable signed sender, envelope and exact message preview. Use existing authorization, delivery receipt scope, expiry and direct reply checks. Refuse truncated previews. (FR-005–FR-007, FR-011, SC-001)
- [X] T012 [US1] Add the sender metadata lookup and enqueue repository in `src/eshopi_agent/bot/outbound_email_repository.py`. Use the account-first lock order. Recheck approved metadata and atomically insert the original receipt, immutable scoped job and temporary payload. Use safe RETURNING columns and verify ambiguous commits by exact scoped receipt/job association. (FR-001, FR-006–FR-009, FR-011, SC-003, SC-004)
- [X] T013 [US1] Wire queueing and safe responses into `src/eshopi_agent/bot/task_management.py` and `src/eshopi_agent/bot/runtime.py`. A successful response identifies the job UUID and reports Queued. Preserve existing tool confirmations and ensure validation errors and logs exclude contents and credentials. (FR-006–FR-009, FR-011, FR-012, SC-001, SC-005)

## Phase 4: User Story 2 — Configure and verify SMTP credentials (P1)

**Independent test** — Configure and verify both TLS and credential modes using controlled
endpoints, with existing IMAP data and no message submission or Telegram call.

- [X] T014 [P] [US2] Add TLS and verification-only adapter tests in `tests/test_smtp_transport.py`. Cover chain/hostname denial, required STARTTLS, post-upgrade EHLO before AUTH, disallowed fallback, timeouts, and zero envelope or DATA commands during verification. (FR-002, FR-004, FR-011, SC-001, SC-002)
- [X] T015 [P] [US2] Add operator and credential security tests in `tests/test_smtp_credentials.py` and `tests/test_smtp_operator.py`. Cover distinct and shared credentials, endpoint/protocol swaps, compare-and-set conflict, dual-revision atomicity, failed updates, revocation and unchanged IMAP state. (FR-001–FR-004, FR-011, FR-012, SC-002, SC-005)
- [X] T016 [US2] Implement standard-library TLS and authentication-only connection logic in `src/eshopi_agent/worker/smtp_transport.py`. Validate certificate chain and hostname, refuse unsupported upgrade, re-EHLO after STARTTLS, and map errors to safe categories without protocol dumps. (FR-002, FR-004, FR-011, SC-002)
- [X] T017 [US2] Extend binding-aware updates in `src/eshopi_agent/worker/credential_store.py` and add operator-side sender profile persistence in `src/eshopi_agent/worker/smtp_profiles.py`. Verify old bindings before endpoint rebind, write fresh ciphertext, enforce locked comparison of verified snapshots, and atomically replace both protocol records in shared mode. Advance the SMTP profile revision without invalidating IMAP cursors or grants on password-only changes. (FR-001–FR-004, FR-011, FR-012, SC-002, SC-005)
- [X] T018 [US2] Implement configure, verify, replace and disable commands in `src/eshopi_agent/worker/email_accounts.py`. Use protected prompts, bot-independent operation, and the existing IMAP password update path with an explicit shared-mode refusal directing the operator to `replace-shared-password`. Require both endpoint checks before the atomic shared update and retain separate-mode replacement. A verification connection cannot submit mail. (FR-001–FR-004, FR-011, FR-012, SC-001, SC-002, SC-005)

## Phase 5: User Story 3 — Dispatch safely, recover, and check status (P1)

**Independent test** — Use pre-seeded approved jobs and a controllable SMTP test server.
Race workers and interrupts around the permit, then retrieve queued, accepted, and
uncertain statuses through the authorized Telegram flow.

- [X] T019 [P] [US3] Add adapter protocol tests in `tests/test_smtp_submission.py` for exact MIME output, mandatory acceptance of all recipients before DATA, no redirect, final rejection versus missing/malformed final reply, and successful DATA followed by QUIT failure. Exercise timeout and cancellation at the subprocess boundary. (FR-004, FR-007–FR-011, SC-001, SC-003, SC-004)
- [X] T020 [P] [US3] Add PostgreSQL lifecycle tests in `tests/test_outbound_email_worker.py` for challenge points before and after the permit, concurrent claims, slow or stale workers, both ambiguous commit paths, actor/bot and profile revocation, expired jobs, indexed batch limits, and terminal payload cleanup. (FR-007–FR-012, SC-003–SC-005)
- [X] T021 [P] [US3] Add status tests in `tests/test_email_delivery_status.py` for literal UUID requests, all persisted user-visible outcomes, missing/foreign equivalence, wrong actor/chat/bot, no confirmation or write, and no content exposure. Verify the limited role has no payload or attempt reads. (FR-009, FR-011, FR-013, SC-006)
- [X] T022 [US3] Add worker transitions in `src/eshopi_agent/worker/outbound_email_repository.py` using the [outbound constraints](data-model.md#outbound-job-records) and [state transitions](data-model.md#state-transitions). Claim through PostgreSQL, enforce the account-first lock order for authorization rechecks, record a single DATA permit and recover only pre-permit work inside the validity window. Fence stale finalizers and preserve uncertainty on unverifiable outcomes. (FR-007–FR-011, SC-003, SC-004)
- [X] T023 [US3] Implement the bounded SMTP subprocess protocol and explicit MAIL/RCPT/DATA in `src/eshopi_agent/worker/smtp_transport.py`. Use verified TLS, exact MIME fields and approved addresses, wait for the parent's one-shot signal before DATA, and kill/reap on interruption. Reuse the established bounded subprocess pattern. (FR-004, FR-007–FR-012, SC-001–SC-004)
- [X] T024 [US3] Wire bounded outbound work, shutdown, expiry and safe history into `src/eshopi_agent/worker/outbound_email_service.py` and `src/eshopi_agent/worker/runtime.py`. Alternate with existing scheduled work, compare profile and credential bindings immediately before external use, use monotonic transport deadlines and PostgreSQL claim time, purge terminal payloads transactionally, and keep model calls out of execution. (FR-007–FR-012, SC-003–SC-005)
- [X] T025 [US3] Implement the scope-filtered metadata status query in `src/eshopi_agent/bot/outbound_email_repository.py` and register `email_delivery_status` in `src/eshopi_agent/bot/smtp_email_tools.py` and `src/eshopi_agent/bot/task_tools.py`. Render only status, timestamps, reference and sanitized reason in `src/eshopi_agent/bot/task_management.py`. Never query payload or submit mail in this path. (FR-009, FR-011, FR-013, SC-006)

## Phase 6: Verification and documentation

- [X] T026 [P] Update usage and deployment documentation in `README.md`, `docs/architecture.md` and `docs/current-functionality.md`. Describe migration/grants, operator verification, confirmation, lookup, accepted versus uncertain outcomes, and existing IMAP compatibility. (FR-001–FR-004, FR-006, FR-009, FR-011–FR-013, SC-002, SC-005, SC-006)
- [X] T027 [P] Update the disposable validation walkthrough in `docs/e2e-test-plan.md` and `specs/009-smtp-email-sending/quickstart.md` against the implemented CLI and schema. Verify the expected success and denial evidence without recording unperformed checks as passed. (FR-001–FR-004, FR-007–FR-013, SC-001–SC-006)
- [X] T028 Run the complete locked QA harness from `.github/workflows/quality.yml` and `README.md`, including PostgreSQL, restricted-role checks, and existing reminder, credential, IMAP and classification regression suites. Inspect log and outcome paths for raw message fields, credential material and provider output. (FR-003, FR-004, FR-006–FR-013, SC-002–SC-006)
- [X] T029 Validate the [smoke-test instructions](quickstart.md) in `specs/009-smtp-email-sending/quickstart.md`. Record live results only when a human operator runs or authorizes the disposable test. Mark all other live checks pending and report safe evidence in the readiness review. (FR-004, FR-007, FR-009, FR-012, FR-013, SC-001, SC-005, SC-006)

## Dependencies & Execution Order

- T001 precedes foundational work. T002 establishes the migration and privilege tests
  before T004–T006. T003 precedes T004 and T005. T005 follows T004 because both change
  the same migration. T006 follows T005.
- US1 and US2 can develop independently after foundation. US1 uses pre-provisioned
  fixture profiles, and US2 uses no Telegram path. Both are required for an actual send.
- US3 test scaffolding can begin after foundation. The worker integration depends on
  T012, T016 and T017. T023 follows T016 and uses the permit boundary from T022.
  T024 follows T022–T023. T025 follows T013 because it extends the same bot files.
- T026 and T027 can run in parallel after the user stories are integrated. T028 and
  T029 follow the integrated implementation. Readiness requires all automated gates and
  separate reporting of pending live checks.

## Parallel Opportunities

- US1 — T007, T008 and T009 build separate fixture and test files.
- US2 — T014 and T015 exercise transport and credential/operator behavior independently.
- US3 — T019, T020 and T021 build separate protocol, persistence and status tests.
- T026 and T027 update different documents. Parallel test drafting does not imply the
  stories can ship without their shared dependencies.

## Implementation Strategy

Validate the foundation, then demonstrate queueing and credential setup independently.
Finish the protected DATA permit, recovery and status path before enabling real SMTP for
the MVP. The smallest shippable slice includes all three stories. Keep the feature branch
local until the user separately authorizes repository publication. Never merge automatically.

## Verification record

The pre-feature baseline was verified from an archive of commit `9cd146f` with
194 default tests and 37 PostgreSQL tests passing. The final locked harness passed
the Python version, dependency lock, Ruff lint and formatting, and mypy checks,
followed by 223 default tests and 45 PostgreSQL tests.

The smoke instructions were checked against the CLI and automated fixtures. The
[quickstart](quickstart.md#verification-record) records confirmed live outcomes and
checks still pending.
