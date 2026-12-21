# Tasks: Execution Evaluation & Feedback

**Inputs** [Approved specification](spec.md), [approved plan](plan.md),
[research](research.md), [data model](data-model.md),
[Telegram contract](contracts/telegram-feedback.md), and [verification guide](quickstart.md).

## Format and Path Conventions

Each task uses a sequential ID. `[P]` marks work that can run alongside the
other tasks named in the dependency section once their prerequisites are met.
Paths are relative to the repository root. Story phases use `[US1]`, `[US2]`,
and `[US3]`.

## Phase 1 — Setup

- [x] T001 Confirm the Feature 013 scope, the Alembic base `alembic/versions/0010_email_recovery.py`, and the locked QA commands in `README.md` and `.github/workflows/quality.yml`. Record any baseline failures in `specs/013-execution-evaluation-feedback/quickstart.md`. (FR-008)

## Phase 2 — Foundation

- [x] T002 Add migration and role integration coverage in `tests/test_email_reply_schema.py` and `tests/test_credential_permissions.py` for pre-existing rows and null observations, invalid or duplicate ratings, restricted key and cleanup access, and denial of comment reads to the Worker. (FR-001, FR-002, FR-004, FR-006, FR-007, FR-008)
- [x] T003 Add the shared ORM fields and one rating table in `src/eshopi_agent/shared/rows.py`, `src/eshopi_agent/shared/email_reply.py`, and `alembic/versions/0011_execution_feedback.py`. Implement [EmailClassification.model_id](data-model.md#existing-execution-evidence), [EmailClassification.model_duration_ms](data-model.md#existing-execution-evidence), [ReplyOperation.model_id](data-model.md#existing-execution-evidence), [ReplyOperation.model_duration_ms](data-model.md#existing-execution-evidence), [DraftFeedback.draft_id](data-model.md#draft-result-and-explicit-feedback), [DraftFeedback.draft_revision](data-model.md#draft-result-and-explicit-feedback), [DraftFeedback.rating](data-model.md#draft-result-and-explicit-feedback), [DraftFeedback.reason](data-model.md#draft-result-and-explicit-feedback), [DraftFeedback.comment](data-model.md#draft-result-and-explicit-feedback), and [DraftFeedback.created_at](data-model.md#draft-result-and-explicit-feedback). (FR-001, FR-002, FR-004, FR-007)
- [x] T004 Update `docs/credential-store-grants.sql` for Worker settlement of the new observations and the rating insert, minimal key access, and column-scoped comment cleanup required by the existing Bot and Worker roles. Verify the upgrade and the permissions with `tests/test_email_reply_schema.py` and `tests/test_credential_permissions.py`. (FR-004, FR-006, FR-007, FR-008)

## Phase 3 — User Story 1: Measure Email Execution Outcomes (P1)

**Independent test** Exercise classification and AI draft generation with success,
failure, uncertainty, and missing metadata. Verify that a classification retry
retains a single outcome and that an unknown submission is never replayed.

- [x] T005 [P] [US1] Add classification adapter and recovery tests in `tests/test_openai_email_classification.py` and `tests/test_email_classification_recovery.py` for a safe provider-reported model, rejected unsafe identifiers, monotonic call duration, known rejection, no-call and interrupted outcomes, rollback before a call, durable retries, and stale claim rejection. (FR-001, FR-002, FR-007, FR-008, SC-001)
- [x] T006 [P] [US1] Add draft and regeneration tests in `tests/test_openai_email_reply.py` and `tests/test_email_reply_operations.py` for safe and rejected model identifiers, active call duration, successful and failed outcomes, missing observations, discovery exclusion, and non-replay after interruption. (FR-001, FR-002, FR-007, FR-008, SC-001)
- [x] T007 [P] [US1] Measure model and timing observations at the existing model-call and claim-fenced settlement boundaries in `src/eshopi_agent/worker/openai_email_classification.py`, `src/eshopi_agent/worker/email_classification.py`, `src/eshopi_agent/worker/email_work_repository.py`, and `src/eshopi_agent/worker/repository.py`. Record [EmailClassification.model_id](data-model.md#existing-execution-evidence) and [EmailClassification.model_duration_ms](data-model.md#existing-execution-evidence) under the current claim. Keep the existing status, reasons, attempts, and retry transitions authoritative. (FR-001, FR-002, FR-007, SC-001)
- [x] T008 [P] [US1] Capture observation and settlement in `src/eshopi_agent/worker/openai_email_reply.py`, `src/eshopi_agent/worker/email_reply_service.py`, and `src/eshopi_agent/worker/email_reply_repository.py` for [ReplyOperation.model_id](data-model.md#existing-execution-evidence) and [ReplyOperation.model_duration_ms](data-model.md#existing-execution-evidence). Preserve existing draft authorization, intent, expiry, failure, and settlement behavior. (FR-001, FR-002, FR-006, FR-007, SC-001)

## Phase 4 — User Story 2: Rate an Exact Draft Result in Telegram (P1)

**Independent test** Rate distinct drafts using both controls and every negative
path. Exercise redisplay, replay after restart, and stale, foreign, or revoked
controls and prompts. Inspect the saved rating and exact revision.

- [x] T009 [P] [US2] Add [Telegram contract](contracts/telegram-feedback.md) coverage in `tests/test_telegram_reply_controls.py` and `tests/test_conversational_reply_flow.py` for both locales, all rating paths, invalid feedback, redisplay, and expired, superseded, foreign, or revoked views and prompts. Verify that replies to deleted or expired prompts are consumed safely and cause no model, revision, or send action. (FR-003, FR-004, FR-006, FR-007, FR-008, SC-002, SC-004)
- [x] T010 [P] [US2] Add persistence regressions in `tests/test_email_reply_feedback.py` for overlapping taps, replay after restart, wrong actor, chat or bot, revoked source or reply grant, expiry, revision races, and safe comment rejection. Verify comment scrubbing on AI regeneration, local revision, draft replacement or expiry, discard, and confirmed outbound handoff while retaining the rating. (FR-004, FR-006, FR-007, FR-008, SC-002, SC-004)
- [x] T011 [US2] Add the rating write path in `src/eshopi_agent/bot/email_reply_repository.py`. Reuse scope, source, grant, and draft locks, recheck the bound view or prompt, and insert once for the exact revision. Apply [DraftFeedback.draft_id](data-model.md#draft-result-and-explicit-feedback), [DraftFeedback.draft_revision](data-model.md#draft-result-and-explicit-feedback), [DraftFeedback.rating](data-model.md#draft-result-and-explicit-feedback), [DraftFeedback.reason](data-model.md#draft-result-and-explicit-feedback), [DraftFeedback.comment](data-model.md#draft-result-and-explicit-feedback), and [DraftFeedback.created_at](data-model.md#draft-result-and-explicit-feedback). Reject unsafe text locally without persisting or echoing it. (FR-003, FR-004, FR-006, FR-007, SC-002, SC-004)
- [x] T012 [US2] Add the two localized rating controls and the negative choice and comment flow in `src/eshopi_agent/bot/result_notifications.py`, `src/eshopi_agent/bot/conversational_email_replies.py`, `src/eshopi_agent/bot/conversation_context_repository.py`, and `src/eshopi_agent/bot/runtime.py`. Reuse scoped callbacks and direct reply anchors. Consume authentic feedback-prompt replies before ordinary command or model routing, even after the binding expires or is deleted. Keep existing draft actions and confirmations. (FR-003, FR-004, FR-006, FR-007, SC-002, SC-004)
- [x] T013 [US2] Clear [DraftFeedback.comment](data-model.md#draft-result-and-explicit-feedback) in the existing payload lifecycle transactions in `src/eshopi_agent/bot/email_reply_repository.py`, `src/eshopi_agent/bot/outbound_email_repository.py`, and `src/eshopi_agent/worker/email_reply_repository.py`. Run the rating persistence and Telegram regressions in `tests/test_email_reply_feedback.py` and `tests/test_telegram_reply_controls.py`. (FR-004, FR-006, FR-007, FR-008, SC-002, SC-004)

## Phase 5 — User Story 3: Capture What the User Did With a Draft (P2)

**Independent test** Use existing Revise, Discard, and confirmed Send flows
without submitting a rating. Verify one correctly linked signal per accepted
action and no signal for abandoned prompts or previews.

- [x] T014 [US3] Add behavioral regressions in `tests/test_email_reply_operations.py`, `tests/test_conversational_reply_flow.py`, and `tests/test_outbound_email_queue.py` for the accepted Revise source version, successful Discard, confirmed Send, and immutable terminal revisions. Check abandoned, denied, stale, and replayed actions, and verify SMTP settlement remains distinct from confirmed Send. (FR-005, FR-006, FR-008, SC-003)
- [x] T015 [US3] Document and verify the [behavioral projections](data-model.md#behavioral-signals) in `specs/013-execution-evaluation-feedback/quickstart.md` using the accepted regenerate operation, discarded draft record, and confirmed outbound job linked to its sealed draft revision. Exercise the same record links in `tests/test_email_reply_operations.py` and `tests/test_outbound_email_queue.py` without creating a second action ledger or changing approval semantics. (FR-005, FR-006, FR-007, SC-003)

## Phase 6 — Documentation and Verification

- [x] T016 Reflect outcome measurement, Telegram feedback eligible scopes, and private comment retention in `README.md` and `docs/current-functionality.md`. Check the walkthrough in `specs/013-execution-evaluation-feedback/quickstart.md` against the implemented controls and evidence. (FR-001, FR-003, FR-005, FR-006, FR-007)
- [x] T017 Run the full locked harness in `README.md`, including PostgreSQL migration, permission, and existing confirmation and SMTP regression suites. Execute safe isolated smoke scenarios where available, review the diff for scope and secrets, and record results and any blocked checks in `specs/013-execution-evaluation-feedback/quickstart.md`. (FR-006, FR-007, FR-008, SC-001, SC-002, SC-003, SC-004)

## Dependencies and Execution Order

- **Foundation** — T001 → T002 → T003 → T004. Each story starts after T004.
- **US1** — T005 and T006 can run in parallel. Complete both before the
  independent classification and reply implementation tasks T007 and T008.
- **US2** — T009 and T010 can run in parallel. Complete both before
  T011 → T012 → T013. US2 does not require the finished US1 instrumentation.
  Avoid editing `src/eshopi_agent/worker/email_reply_repository.py` in T008 and
  T013 concurrently.
- **US3** — The story uses existing action records and does not depend on
  ratings or observation fields being populated. Start T014 after T006 and
  T009 finish to avoid test-file conflicts, then complete T015.
- **Release verification** — Finish all three stories before T016 and T017.
  T017 follows the documentation update so the smoke commands match the final behavior.

## Parallel Examples

- **US1** — Develop the classification and reply regressions independently.
  Once both are available, implement the separate Worker settlement paths.
- **US2** — Develop Telegram interaction tests and PostgreSQL role and rating
  regressions in separate files.
- **US3** — Exercise the state projections after the existing path tests are
  updated. T014 and T015 are sequential because they share test files.

## Implementation Strategy

Deliver US1 first to produce reliable execution evidence. Add US2 for direct
ratings and US3 for behavior from existing records. All three are in Feature
013 release scope. Verify each increment independently and run the complete
release suite before requesting human review.
