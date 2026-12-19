---
description: Dependency-ordered implementation tasks for AI Email Reply Generation
---

# Tasks - AI Email Reply Generation

**Inputs** — [Approved specification](spec.md), [approved plan](plan.md), [data model](data-model.md),
[research](research.md), [contracts](contracts/email-reply-generation.md), and [verification guide](quickstart.md).

**Implementation gate** — The user approved implementation of these tasks.

Tasks marked [P] can run alongside other marked tasks once their prerequisites are ready.
Write the story's automated tests before its implementation and observe the expected failures
where the tests can run against the baseline. Use synthetic mail and disposable databases.

## Phase 1 - Setup

- [X] T001 Confirm the feature branch and pinned tooling in `pyproject.toml`, `uv.lock`, and `.github/workflows/quality.yml`. Run the locked QA baseline and disposable PostgreSQL suite using `README.md` and `docs/e2e-test-plan.md`. (FR-011, SC-005)

## Phase 2 - Foundational persistence, authorization, and configuration

- [X] T002 [P] Add migration and role integration coverage in `tests/test_email_reply_schema.py` using `tests/fixtures/outbound_email.py` and `tests/fixtures/email_monitoring.py`. Upgrade from revision 0007 and check existing credentials, monitors, classifications, and outbound history. Verify scoped-grant uniqueness, leases, open-draft uniqueness, reply links, and role denial of credential and payload access. (FR-001, FR-003, FR-006, FR-008, FR-010, FR-011)
- [X] T003 [P] Add launcher and runtime configuration tests in `tests/test_setup_env.py`, `tests/test_launcher_validation.py`, and `tests/test_email_reply_configuration.py`. Check default off, protected Bot and Worker settings, Bot task-management dependency, Worker model and key requirements for either AI feature, role switching, and backward compatibility. (FR-003, FR-011, SC-005)
- [X] T004 Define scoped reply types and source authorization in `src/eshopi_agent/shared/email_reply.py` and database checks in `src/eshopi_agent/shared/email_reply_authorization.py`. Implement the [private identity, source snapshot, IMAP identity, and grant scope](data-model.md#identity-and-authorization), and the [lock ordering and live rechecks](data-model.md#lifecycle). Separate monitor access, mailbox reply-AI permission, and SMTP authority. Map stale and foreign identities to safe denials. (FR-001, FR-002, FR-003, FR-009)
- [X] T005 Add SQLAlchemy mappings in `src/eshopi_agent/shared/rows.py` and additive migration `alembic/versions/0008_ai_email_reply.py`. Implement [operation and input fields](data-model.md#records) for `email_reply_operations.kind`, `email_reply_operations.state`, source snapshot, scoped origin receipt, reply-AI grant ID, optional requested draft ID and revision, claim token, lease deadline, eligible and model-dispatch timestamps, and `email_reply_operation_inputs` operation ID, supported-language override, facts and instructions. Implement the same section's `email_reply_ai_grants` UUID, private scope, account generation, mailbox and activation/revocation fields, `email_reply_message_refs` scoped UIDVALIDITY/UID, INTERNALDATE, display subject and expiry, `email_reply_drafts` source snapshot, grant ID, current revision, lifecycle state and expiry, and `email_reply_draft_payloads` draft ID, body, recipient, subject and thread tuple. Apply the canonical uniqueness, index, state and nullability rules, including [`outbound_email_jobs.reply_draft_id`, `outbound_email_payloads.in_reply_to`, and `outbound_email_payloads.references`](data-model.md#records). (FR-002, FR-003, FR-006, FR-007, FR-008, FR-009, FR-010)
- [X] T006 Apply the [role matrix](data-model.md#migration-and-role-boundaries) in `docs/credential-store-grants.sql`. Limit grant policy writes to the Bot, operations and content access to what each runtime requires, and preserve existing Credential Operator and SMTP protections. Run the restricted-role checks in `tests/test_email_reply_schema.py`. (FR-001, FR-003, FR-010, FR-011)
- [X] T007 Wire protected `ReplyGenerationEnabled`, `-EmailReplyEnabled`, and `ESHOPI_EMAIL_REPLY_ENABLED` through `scripts/setup-env.ps1`, `scripts/validate-launch.py`, `src/eshopi_agent/bot/runtime.py`, and `src/eshopi_agent/worker/runtime.py`. Apply T003's compatibility and preflight checks through normal startup. (FR-003, FR-011, SC-005)

## Phase 3 - User Story 1 — Select a received email and draft a reply (P1)

**Independent test** — Put same-subject synthetic mail into two inboxes. Grant reply-AI
access to one, select an opaque reference, and obtain a grounded draft in the correct
language through a direct request. Check that the other account and a foreign chat
are denied and that no mail is queued.

### Automated tests

- [X] T008 [P] [US1] Test the private Telegram contract in `tests/test_email_reply_operations.py`. Cover exact alias and UUID parsing, scope denial, grant notice and confirmed enable/revoke, direct draft request with no second confirmation, mutation replay, safe lookup responses, and existing Bot command routing. (FR-001, FR-002, FR-003, FR-010, SC-001, SC-002)
- [X] T009 [P] [US1] Test read-only IMAP discovery and retrieval in `tests/test_email_reply_imap.py` using synthetic protocol replies. Cover sparse UIDs, UIDVALIDITY change, missing and malformed data, expunged mail, read-only flags and unchanged monitor cursors, addressing ambiguity, malformed thread headers, and subprocess timeout/reaping. (FR-002, FR-005, FR-007, FR-010, FR-011, SC-001)
- [X] T010 [P] [US1] Test the strict Responses adapter and local renderer in `tests/test_openai_email_reply.py`. Cover English and Polish, supported override, ambiguity and missing facts, injection in original and proposed output, unsupported phrases or facts, refusals and incomplete output, and absence of routing fields, secrets, and raw provider output from observable results. (FR-004, FR-005, FR-010, SC-003)
- [X] T011 [P] [US1] Test durable operation and draft creation in `tests/test_email_reply_operations.py` with PostgreSQL and stub IMAP/model boundaries. Cover duplicate requests, competing claims, restart, expiry, revocation before read, dispatch and publication, no replay after uncertain dispatch, grant reactivation with a new ID, and original-content absence from persistence. (FR-001, FR-003, FR-006, FR-009, FR-010, SC-001, SC-002, SC-003)

### Implementation

- [X] T012 [US1] Implement scoped policy mutations, direct request receipts, and safe discovery and generation status in `src/eshopi_agent/bot/email_reply_repository.py`. Bind each user request to the exact source and current grant, deduplicate concurrent or replayed requests, and verify any lost enqueue acknowledgement from persisted scope and receipt. (FR-001, FR-002, FR-003, FR-006, FR-009, FR-010)
- [X] T013 [US1] Integrate the literal discovery, lookup, grant management, and draft commands in `src/eshopi_agent/bot/email_reply_commands.py`, `src/eshopi_agent/bot/task_confirmation.py`, and `src/eshopi_agent/bot/runtime.py`. Require confirmed policy changes and enqueue explicit drafting directly under active policy. Keep original message data and literal user blocks outside Bot tool inference. (FR-001, FR-002, FR-003, FR-005, FR-010)
- [X] T014 [US1] Add bounded discovery and exact message fetch to `src/eshopi_agent/worker/email_imap.py`. Reuse verified TLS, bound credentials, deadlines and read-only IMAP. Validate namespace and message identifiers and derive the one reply recipient, subject and thread locally under the [IMAP contract](contracts/email-reply-generation.md#worker-to-imap). (FR-002, FR-005, FR-007, FR-010)
- [X] T015 [US1] Add the no-tool Responses adapter and bounded local renderer in `src/eshopi_agent/worker/openai_email_reply.py` using the [provider contract](contracts/email-reply-generation.md#worker-to-drafting-provider). Render allowlisted phrases and validated explicit user facts. Return safe reason codes for unsupported, failed, or ambiguous results. (FR-004, FR-005, FR-010)
- [X] T016 [US1] Claim and settle operations in `src/eshopi_agent/worker/email_reply_repository.py`. Implement [lifecycle and dispatch fencing](data-model.md#lifecycle), initial draft publication, and bounded cleanup of lookup metadata and operation inputs. Recheck live grants against the accepted request at each effect and fence late results. Persist safe IDs, timestamps and outcomes. (FR-001, FR-003, FR-006, FR-009, FR-010)
- [X] T017 [US1] Connect the operation processor in `src/eshopi_agent/worker/email_reply_service.py` and `src/eshopi_agent/worker/runtime.py`. Process the bounded Worker lane alongside the existing scheduler. Enforce the global feature flag before new reply operations, dispatch minimized content and keep mailbox and classification workloads independent. (FR-002, FR-003, FR-004, FR-010, FR-011, SC-005)

## Phase 4 - User Story 2 — Review and manage a draft (P1)

**Independent test** — Reopen a seeded or generated draft after restart, edit and
regenerate it under the active grant, and discard it. Verify only the latest revision
can be reviewed for sending and that failed regeneration preserves the previous draft.

### Automated tests

- [X] T018 [P] [US2] Test draft view, direct literal edit, and direct AI revision or regeneration in `tests/test_email_reply_operations.py`. Cover actor and chat denials, inactive grants, literal body handling, failed generation, retention of the old text, and signed discard. (FR-001, FR-003, FR-005, FR-006, FR-009, SC-002)
- [X] T019 [P] [US2] Test persisted draft lifecycle in `tests/test_email_reply_operations.py` with PostgreSQL. Cover reopen across restart and lookup expiry, stale edit and regeneration, write races, expiry without housekeeping, payload purging, and revoke/regrant without revival of old work. (FR-003, FR-006, FR-009, FR-010, SC-002)

### Implementation

- [X] T020 [US2] Add scoped draft review, revision-checked literal edits, regeneration requests and signed discard to `src/eshopi_agent/bot/email_reply_repository.py`, `src/eshopi_agent/bot/email_reply_commands.py`, and `src/eshopi_agent/bot/task_confirmation.py`. Parse a literal body locally, keep addressing and headers under application control, and invalidate earlier send previews on successful changes. (FR-001, FR-003, FR-005, FR-006, FR-007, FR-009, FR-010)
- [X] T021 [US2] Add revision-fenced regeneration and expiring draft cleanup to `src/eshopi_agent/worker/email_reply_repository.py` and `src/eshopi_agent/worker/email_reply_service.py`. Reuse original source retrieval and the fenced model call. Apply the [draft transition, payload and expiry rules](data-model.md#lifecycle), including one active draft per source and safe replacement after grant revocation. (FR-003, FR-004, FR-006, FR-009, FR-010, SC-002)

## Phase 5 - User Story 3 — Confirm, send, and track a threaded reply (P1)

**Independent test** — Use a reviewed draft and disposable SMTP fixture. Verify zero
queue entries before direct send confirmation, one durable job after replays and competing
confirmations, exact reviewed content and reply headers, and a scoped status. Check that
revocation before the DATA permit prevents submission.

### Automated tests

- [X] T022 [P] [US3] Test Feature 009 send-preview and confirmation reuse in `tests/test_email_reply_operations.py`. Verify no send from a drafting or revision request, direct private approval of the complete preview, denial of truncation and tampering, expiry, and stale or discarded draft rejection. (FR-001, FR-006, FR-007, FR-008, FR-009, SC-002, SC-004)
- [X] T023 [P] [US3] Test atomic handoff in `tests/test_email_reply_operations.py` with PostgreSQL. Cover distinct receipt keys competing for one draft, queued drafts resisting changes, grant and sender changes, lost commit recovery, draft body purge, and safe scoped status lookup. (FR-001, FR-003, FR-006, FR-008, FR-009, FR-010, SC-004)
- [X] T024 [P] [US3] Test SMTP worker authorization and threading in `tests/test_email_reply_operations.py` with the disposable SMTP protocol peer. Cover one DATA permit across workers, revocation between SMTP stages, invalid or injected header values, the exact MIME thread and reviewed content, uncertainty with no replay, and existing user-written SMTP sending. (FR-003, FR-005, FR-007, FR-008, FR-009, FR-011, SC-004, SC-005)

### Implementation

- [X] T025 [US3] Add the exact send preview and direct expiring confirmation in `src/eshopi_agent/bot/email_reply_commands.py`, `src/eshopi_agent/bot/task_confirmation.py`, and `src/eshopi_agent/bot/runtime.py`. Bind private scope, current draft revision, both mailbox grants, sender revisions, envelope, body and validated thread digest. Reuse Feature 009 confirmation and status handling. (FR-001, FR-007, FR-008, FR-009)
- [X] T026 [US3] Extend `src/eshopi_agent/bot/outbound_email_repository.py` and `src/eshopi_agent/shared/outbound_email.py` for one transactional reply handoff. Recheck live authority and the draft, insert the existing receipt and job/payload with the [unique reply link and typed thread fields](data-model.md#records), mark the draft queued and purge its payload. Recover status through the existing scoped job lookup. (FR-003, FR-006, FR-007, FR-008, FR-009, FR-010)
- [X] T027 [US3] Enforce reply authorization in `src/eshopi_agent/worker/outbound_email_repository.py` and `src/eshopi_agent/worker/outbound_email_service.py` before SMTP connection, when acquiring DATA permission, and at live permit verification. Keep manual send behavior and existing irrevocable boundary, terminal outcomes, and no-replay guarantees. (FR-003, FR-008, FR-009, FR-011, SC-004, SC-005)
- [X] T028 [US3] Revalidate and serialize reply-only `In-Reply-To` and `References` in `src/eshopi_agent/worker/smtp_transport.py` through the existing subprocess and MIME path. Use the [canonical typed header limits](data-model.md#records). Keep arbitrary headers out and verify ordinary messages retain their current serialization. (FR-005, FR-007, FR-008, FR-011, SC-004)

## Phase 6 - Documentation and verification

- [X] T029 [P] Update usage and deployment guidance in `README.md`, `docs/current-functionality.md`, and `specs/010-ai-email-reply-generation/quickstart.md`. Verify role setup, migration and enablement order, direct drafting, revocation, exact send confirmation, failure recovery, and privacy limits against the implemented commands. (FR-003, FR-008, FR-009, FR-010, FR-011)
- [X] T030 Run the complete locked QA harness in `.github/workflows/quality.yml` and disposable PostgreSQL checks documented in `README.md`. Verify existing monitoring, classification, credential isolation and manual SMTP behavior, plus Feature 010 cases. Review logs, fixtures, grants, and diffs for unintended disclosure. Record automated results in `specs/010-ai-email-reply-generation/quickstart.md`. (FR-011, SC-001, SC-002, SC-003, SC-004, SC-005)
- [ ] T031 Run the operator E2E procedure when the authorized disposable Telegram, IMAP, SMTP and model environment is available. Record observed acceptance, revocation, headers, delivery status and any pending cases separately from fixture results in `specs/010-ai-email-reply-generation/quickstart.md`. Keep test message content and secrets out of the evidence. (FR-011, SC-004, SC-005)

## Dependencies and execution order

- Setup precedes the foundation. Foundational tests T002 and T003 can run in parallel.
  Complete scoped types and migration before checking deployed grants. All stories use
  the foundation.
- US1 creates the first durable draft and operation pipeline. US2 extends that pipeline
  and US3 consumes the draft and revision contract. Verify US2 and US3 in isolation with
  seeded drafts, then exercise the shared edit/send races together.
- Within US1, T008–T011 are independent test files. T014 and T015 can be developed on
  their respective interfaces before T017 joins them to T012–T016.
- Within US2, T018 and T019 can be written together. T020 and T021 can be developed
  against the same revision contract in distinct Bot and Worker files.
- Within US3, T022–T024 can be written together. T025–T026 build the handoff and T027–T028
  build the Worker continuation. Run the round-trip suite once both sides are wired.
- The final verification phase follows integration of all three stories. Run the E2E
  procedure only in the authorized disposable environment and track unavailable cases.

## Implementation strategy

Start with US1 as the first demonstrable increment. Show that a deliberate request
can produce a grounded draft in the correct mailbox scope without queueing email.
Add persistent review and revision in US2. Add direct send confirmation and the threaded
SMTP path in US3. Complete the full feature and regression gates before release review.
Commit, push and merge each require the repository's applicable human authorization.
