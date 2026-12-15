# Tasks: Secure Credential Store

**Feature** 007
**Gate** Implementation complete. See the [manual smoke-test record](quickstart.md#manual-smoke-tests) for confirmed and pending checks. Human review remains pending.
**Inputs** [Specification](spec.md), [plan](plan.md), [data model](data-model.md),
[research](research.md), [contract](contracts/credential-store.md), and [quickstart](quickstart.md).

## Format and Path Conventions

Tasks use repository-relative paths. Tasks marked `[P]` can run together after
their listed dependencies. Run a story's tests before its implementation.

## Phase 1 — Setup

- [x] T001 Verify the existing pinned QA baseline using `README.md`, `pyproject.toml`, and `.github/workflows/quality.yml`. Record reminders and IMAP regressions, including the disposable PostgreSQL suite (FR-005, FR-007, SC-004).
- [x] T002 Add isolated fixture support in `tests/fixtures/credential_store.py` using generated keys, two fake accounts, non-owner database connections, isolated legacy and restore schemas, leak sentinels, and independently controlled transactions. Reuse `tests/fixtures/email_monitoring.py` where practical (depends on T001, FR-003, FR-005–FR-008, SC-001–SC-005).
- [x] T003 Pin a compatible `cryptography` release in `pyproject.toml` and update `uv.lock`. Verify supported Python environments and run the locked dependency gates from `README.md` (depends on T001, FR-001, FR-002, SC-001, SC-002).

## Phase 2 — Foundations

- [x] T004 Specify additive-schema and uniqueness regression tests in `tests/test_credential_schema.py` against Feature 006 and an empty database. Verify preserved IDs and concurrent uniqueness, including equivalent normalized endpoints, exact case-sensitive usernames, disabled accounts, and existing alias behavior (depends on T002, FR-001, FR-007, SC-004, SC-005).
- [x] T005 Extend account, credential and key-verifier mappings in `src/eshopi_agent/shared/rows.py`. Follow the [canonical fields](data-model.md#field-references) `email_accounts.id`, `email_accounts.alias`, `email_accounts.host`, `email_accounts.port`, `email_accounts.enabled`, `email_accounts.authorization_generation`, `email_accounts.login`, `credential_records.integration`, `credential_records.account_id`, `credential_records.envelope_version`, `credential_records.ciphertext`, `credential_records.revision`, `credential_key_checks.id`, `credential_key_checks.encryption_key_check`, and `credential_key_checks.deployment_challenge` (depends on T004, FR-001–FR-003, FR-006–FR-008, SC-001–SC-004).
- [x] T006 Add `alembic/versions/0004_credential_store.py` for the additive schema. Verify `tests/test_credential_schema.py` with the existing host, port and username constraint active and no plaintext password staging (depends on T004, T005, FR-001, FR-002, FR-007, FR-008, SC-001, SC-004).

## Phase 3 — User Story 1: Provision and update IMAP credentials (P1)

**Independent test** Provision two accounts using synthetic inputs, attempt duplicate registration, update one password, and verify both records preserve account ownership and only the authorized account changes.

### Tests

- [x] T007 [P] [US1] Test versioned password envelope round trips, account and endpoint binding, rejection of malformed or incorrect keys, and ciphertext differing from the input password in `tests/test_credential_crypto.py`. (depends on T003, T006, FR-001–FR-003, FR-008, SC-001, SC-002).
- [x] T008 [P] [US1] Test protected operator ingress, duplicate aliases and endpoint-username tuples, account rebind denial, password replacement, rejected or stale concurrent updates, preservation of monitor state, and categorical diagnostics in `tests/test_credential_provisioning.py`. Include concurrent provisioning with host case, trailing dot, default port, and case-distinct usernames (depends on T006, FR-001–FR-004, FR-006, FR-008, SC-001, SC-002, SC-005).

### Implementation

- [x] T009 [US1] Implement Fernet password envelopes and the deployment key verifier in `src/eshopi_agent/worker/credential_crypto.py`. Validate encoding and envelope version. Keep passwords and keys outside diagnostic objects. (depends on T007, FR-001–FR-003, FR-008, SC-001, SC-002).
- [x] T010 [US1] Implement the reusable write boundary and external key loading in `src/eshopi_agent/worker/credential_store.py`. Initialize the verifier once and check the Fernet key before writes. Provision atomically with the protected username and bound encrypted password. Condition replacement on the expected credential revision and preserve saved state on conflict or failure. (depends on T006, T008, T009, FR-001–FR-004, FR-006, FR-008, SC-001, SC-003, SC-005).
- [x] T011 [US1] Wire provisioning and password replacement through protected inputs in `src/eshopi_agent/worker/email_accounts.py`. Keep usernames and passwords out of command arguments and preserve IDs, grants, schedules and cursors for same-identity replacement. Map collisions and failed saves to safe outcomes (depends on T008, T010, FR-001, FR-004, FR-006, FR-008, SC-001, SC-005).

## Phase 4 — User Story 2: Keep decrypted credentials within the worker boundary (P1)

**Independent test** Use two accounts with different secrets and an isolated bot database role. Exercise a normal bot confirmation, an authorized worker read, and invalid or substituted credentials. Verify no IMAP connection happens for denied cases.

### Tests

- [x] T012 [P] [US2] Test real PostgreSQL privileges, including bot denial on username, encrypted password and key-verifier reads and updates, denied public function execution, and successful metadata locking during bot task confirmation in `tests/test_credential_permissions.py` (depends on T006, FR-003, FR-005, FR-008, SC-002).
- [x] T013 [P] [US2] Test authorized worker lookup and zero network connections for a missing or incorrect key, corrupt payloads, wrong bindings, disabled accounts, stale permits, and unavailable storage in `tests/test_credential_worker.py`. Verify a healthy second account proceeds and that no username, password, key, or ciphertext reaches child environment, Telegram, model input, history, or diagnostics (depends on T011, FR-002, FR-003, FR-005, FR-008, SC-001, SC-002).

### Implementation

- [x] T014 [US2] Apply distinct non-owner database grants and the restricted locking metadata function in `alembic/versions/0004_credential_store.py`. Update `src/eshopi_agent/bot/task_repository.py` to use only scoped metadata and preserve existing transactional locks. Validate with `tests/test_credential_permissions.py` (depends on T012, FR-003, FR-005, FR-008, SC-002).
- [x] T015 [US2] Implement read-side decryption and fail-closed validation in `src/eshopi_agent/worker/credential_store.py`. Verify the deployment key and compare integration, account ID, endpoint and revision with the authorized context. Return the username from the same authorized account row. Surface safe errors only. (depends on T009, T010, T013, FR-002, FR-003, FR-005, FR-008, SC-001, SC-002).
- [x] T016 [US2] Connect the store to the approved read permit in `src/eshopi_agent/worker/email_repository.py`, `src/eshopi_agent/worker/email_monitor.py`, and `src/eshopi_agent/worker/runtime.py`. Preserve the protected subprocess input and minimal child environment in `src/eshopi_agent/worker/email_imap.py`. Load credentials for the authorized account only, keep provider I/O outside transactions, and remove ambient per-account secrets from the normal worker after cutover (depends on T013–T015, FR-003, FR-005, FR-007, FR-008, SC-001, SC-002, SC-004).

## Phase 5 — User Story 3: Migrate existing accounts and recover credentials (P1)

**Independent test** Interrupt and resume importing a Feature 006 database with disabled and unimported accounts. Restore a post-cutover backup in isolation and verify recovery with its original external key.

### Tests

- [x] T017 [P] [US3] Test backup and restore in `tests/test_credential_recovery.py`. Restore an isolated snapshot containing enabled and disabled accounts. Validate the original key and bindings locally. Repeat with a missing or incorrect key and verify zero accepted reads, writes or IMAP calls. Verify concurrent initialization accepts only the committed verifier and that a populated store missing its verifier fails closed. (depends on T016, FR-002, FR-003, FR-008, SC-002, SC-003).
- [x] T018 [P] [US3] Test Feature 006 upgrade and interrupted or rejected imports in `tests/test_credential_migration.py`. Inspect new persistence and staging for plaintext passwords and check CLI output, diagnostics and the child environment for leaks. Verify unimported accounts reserve their original tuple, old workers cannot continue after cutover, and saved monitor data is preserved. (depends on T016, FR-001, FR-005, FR-007, FR-008, SC-001, SC-002, SC-004).

### Implementation

- [x] T019 [US3] Implement protected password import in `src/eshopi_agent/worker/credential_admin.py`. Match the existing protected username and endpoint. Write only encrypted passwords and allow retry without overwriting an existing import. Preserve the existing unique account tuple for rows awaiting passwords. (depends on T018, FR-001, FR-004, FR-007, FR-008, SC-001, SC-004).
- [x] T020 [US3] Implement gated cleanup in `alembic/versions/0005_credential_cutover.py` and `src/eshopi_agent/worker/credential_admin.py`. Keep the username column and composite unique constraint, and remove the legacy credential reference only after verifying imports and explicitly accounting for pending accounts. Prevent rollback to legacy environment-based credential lookup after cutover. (depends on T018, T019, FR-001, FR-005, FR-007, FR-008, SC-001, SC-002, SC-004).
- [x] T021 [US3] Run migration and key recovery scenarios in `tests/test_credential_recovery.py` and `tests/test_credential_migration.py`. Verify the original Feature 006 schedule, authorization, read-only and notification behavior (depends on T017, T018, T019, T020, FR-003, FR-005–FR-008, SC-002–SC-005).

## Phase 6 — Polish and cross-cutting checks

- [x] T022 [P] Update `README.md`, `docs/architecture.md`, and `specs/007-secure-credential-store/contracts/credential-store.md` with protected inputs, role setup, maintenance cutover, legacy data retention, and key custody. Document separate backup of the Fernet key, a protected key reference and an isolated restore drill (depends on T021, FR-003–FR-008, SC-001–SC-004).
- [x] T023 [P] Turn `specs/007-secure-credential-store/quickstart.md` into runnable setup, password replacement, cutover, and recovery scenarios using protected key inputs and safe evidence. Identify unobserved live checks as pending (depends on T021, FR-001–FR-008, SC-001–SC-005).
- [x] T024 [P] Review credential flows and redacted diagnostics in `src/eshopi_agent/bot/task_repository.py`, `src/eshopi_agent/worker/credential_store.py`, `src/eshopi_agent/worker/credential_admin.py`, and `alembic/versions/0005_credential_cutover.py`. Verify no username or secret access through bot packaging or account queries, no plaintext password staging, and no secret-bearing restore evidence (depends on T021, FR-003, FR-005, FR-007, FR-008, SC-002, SC-004).
- [x] T025 Run every locked gate in `README.md` and `.github/workflows/quality.yml`, including default and PostgreSQL suites. Record exact automated results and pending manual checks in `specs/007-secure-credential-store/quickstart.md` (depends on T022–T024, FR-001–FR-008, SC-001–SC-005).

## Dependencies and Execution Order

Setup precedes the additive foundation. Story 1 proves durable provisioning. Story 2
adds the worker read path and bot isolation. Story 3 exercises the migration
and recovery procedures against those paths. Finish the documentation, audit, and full
QA after all three stories. Each independent scenario can use synthetic accounts.

### Parallel Examples

- Run T007 and T008 after the additive schema is available.
- Run T012 and T013 once T011 is complete.
- Run T017 and T018 after T016.
- Run T022 through T024 after T021, then run T025.

## Implementation Strategy

Prove the credential store on disposable accounts, verify the existing IMAP behavior
and bot privilege boundary, then exercise the upgrade and operational recovery paths.
Review all three increments together before delivery.
