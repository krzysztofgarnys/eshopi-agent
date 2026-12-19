# Tasks - Conversational Context and Automatic Result Delivery

**Inputs** — [Specification](spec.md), [plan](plan.md), [research](research.md),
[data model](data-model.md), [Telegram contract](contracts/telegram-replies.md) and
[verification guide](quickstart.md).

**Implementation gate** — The user approved implementation from this plan and checklist.
Write story tests first and verify against the appropriate
baseline. [P] indicates independent files and no dependency on another task in that
parallel group.

## Phase 1 - Setup

- [X] T001 Verify the Feature 011 branch and pinned tooling in `pyproject.toml`, `uv.lock` and `.github/workflows/quality.yml`. Record the locked QA and disposable PostgreSQL baseline using `README.md`. (FR-010, FR-011, SC-005)

## Phase 2 - Foundation

- [X] T002 [P] Write additive migration, historical enrollment and restricted-role tests in `tests/test_conversational_reply_schema.py` using `tests/fixtures/credential_store.py` and `tests/fixtures/email_monitoring.py`. Verify old records and permissions, scope and duplicate constraints, defaults and prohibited Worker/operator access. (FR-002, FR-003, FR-007, FR-010, FR-011)
- [X] T003 [P] Add opt-in and preflight tests in `tests/test_setup_env.py` and `tests/test_conversational_reply_configuration.py`. Cover pre-existing protected profiles, disabled defaults, Bot-only setting and Feature 010/task requirements. (FR-007, FR-010, FR-011)
- [X] T004 Implement the additive migration `alembic/versions/0009_conversational_replies.py`, mappings in `src/eshopi_agent/shared/conversational_replies.py` and register them in `alembic/env.py`. Map [context fields](data-model.md#conversation_contexts) `conversation_contexts.scope`, `conversation_contexts.focus`, `conversation_contexts.clarification`, `conversation_contexts.locale`, `conversation_contexts.revision`, `conversation_contexts.expires_at` and [view fields](data-model.md#conversation_views) `conversation_views.scope`, `conversation_views.message_id`, `conversation_views.references`, `conversation_views.actions`, `conversation_views.expires_at`. Map [notice fields](data-model.md#result_notifications) `result_notifications.source`, `result_notifications.state`, `result_notifications.claim_token`, `result_notifications.lease_until`, `result_notifications.dispatch_at`, `result_notifications.view_id`, `result_notifications.safe_reason`. Add [existing record fields](data-model.md#existing-records) `email_reply_operations.result_draft_revision` and `email_reply_draft_payloads.courtesy_spans` in `src/eshopi_agent/shared/email_reply.py` with compatible nullable upgrades and required indexes and constraints. (FR-001, FR-002, FR-003, FR-006, FR-007, FR-009, FR-010)
- [X] T005 Apply the [role matrix](data-model.md#role-access-and-migration) in `docs/credential-store-grants.sql` and run the restricted-role tests in `tests/test_conversational_reply_schema.py`. Grant the Worker only the existing-record column writes required by the design. (FR-007, FR-009, FR-010, FR-011)
- [X] T006 Add the protected Bot switch and conditional validation in `scripts/setup-env.ps1`, `scripts/validate-launch.py` and `src/eshopi_agent/bot/runtime.py`. Preserve existing application profiles and startup behavior. (FR-007, FR-010)

## Phase 3 - US1 Receive results automatically (P1)

**Independent test** — With synthetic messages, receive discovery, draft and reply
delivery outcomes automatically. Race two claimants and restart before a ready
result dispatches. Inject an uncertain Telegram acknowledgement and verify no replay.

- [X] T007 [P] [US1] Test atomic notice enrollment, replay, history exclusion and restricted scope in `tests/test_result_notification_repository.py`. Cover failed inserts, ambiguous commits, reply versus ordinary SMTP and existing jobs at upgrade. (FR-001, FR-002, FR-007, FR-010, SC-001, SC-004)
- [X] T008 [P] [US1] Test the Bot notification boundary in `tests/test_conversational_reply_flow.py`. Cover success and safe error text, locale, eligible terminal outcomes, out-of-order results, an obsolete output revision, revoked permissions and stopped Bot or unknown Telegram acknowledgements. (FR-001, FR-002, FR-004, FR-007, FR-009, SC-001, SC-003, SC-004)
- [X] T009 [US1] Add scoped notice enrollment to successful initial inserts in `src/eshopi_agent/bot/email_reply_repository.py` and `src/eshopi_agent/bot/outbound_email_repository.py`. Pass initiating locale from the authorized handler and keep queue, receipt and notice inserts atomic. (FR-001, FR-002, FR-010)
- [X] T010 [US1] Record the [output revision](data-model.md#existing-records) `email_reply_operations.result_draft_revision` in each successful settlement path in `src/eshopi_agent/worker/email_reply_repository.py`. Exercise the persisted output revision in `tests/test_conversational_reply_flow.py` and preserve the regeneration regression cases in `tests/test_email_reply_operations.py`. (FR-001, FR-005, FR-006, FR-009)
- [X] T011 [US1] Implement terminal-source selection and leased claims in `src/eshopi_agent/bot/result_notification_repository.py`. Apply the [dispatch transitions](data-model.md#transitions-and-locking), bind the live claim to one committed post fence, and settle uncertain claims without replay. Exercise store races in `tests/test_result_notification_repository.py`. (FR-001, FR-002, FR-007, FR-009, SC-004)
- [X] T012 [US1] Render authorized end states through the existing reply and delivery projections in `src/eshopi_agent/bot/result_notifications.py` and `src/eshopi_agent/bot/email_reply_repository.py`. Recheck live authority at dispatch, use a generic outcome after source revocation, withhold obsolete controls, and localize the safe notice. (FR-001, FR-004, FR-005, FR-007, FR-009)
- [X] T013 [US1] Run the bounded notifier alongside polling in `src/eshopi_agent/bot/runtime.py` and `src/eshopi_agent/bot/result_notifications.py`. Reuse the Bot client, publish once after the fence, bind the confirmed message ID and leave ambiguous delivery for user-initiated lookup. (FR-001, FR-002, FR-009, FR-010)

## Phase 4 - US2 Continue the conversation without UUIDs (P1)

**Independent test** — Select references from two same-subject mailbox lists using
English and Polish. Restart during the workflow. Verify the selected item, safe
shortening and ambiguity prompts without copying IDs.

- [X] T014 [P] [US2] Test bilingual parsing and resolution in `tests/test_conversational_email_replies.py`. Cover ordinals, direct anchors, newest eligible reply, explicit aliases, shortening, mixed results, legacy command precedence, and no effect from ambiguity or untrusted text. (FR-003, FR-004, FR-005, FR-007, FR-009, FR-010, SC-002, SC-003)
- [X] T015 [P] [US2] Test context, expiry and revision races in `tests/test_conversational_reply_flow.py`. Cover restart, no focus change from late results, superseded clarification, unrelated chats, stale source/deadline and replayed selection. (FR-003, FR-005, FR-006, FR-007, FR-011, SC-002, SC-003)
- [X] T016 [US2] Implement scope, conditional focus updates, verified view anchors and bounded expiry in `src/eshopi_agent/bot/conversation_context_repository.py`. Apply the [context and view rules](data-model.md#conversation_contexts) and preserve displayed order when resolving reply-to targets. (FR-003, FR-005, FR-007, FR-009)
- [X] T017 [US2] Implement bilingual request parsing, selection and clarification in `src/eshopi_agent/bot/conversational_email_replies.py` and integrate with `src/eshopi_agent/bot/task_management.py` and `src/eshopi_agent/bot/runtime.py`. Keep valid Feature 010 literal forms and a safe response for ambiguous reply intents. (FR-003, FR-004, FR-005, FR-009, FR-010)
- [X] T018 [US2] Extract typed draft and discovery actions from `src/eshopi_agent/bot/email_reply_commands.py`. Extend `src/eshopi_agent/bot/email_reply_repository.py` so contextual request and effect checks carry the trusted displayed source and expected revision into the transaction. Preserve legacy scope and mutation receipts. (FR-004, FR-005, FR-006, FR-007, FR-010)
- [X] T019 [US2] Record validated `email_reply_draft_payloads.courtesy_spans` per the [payload provenance rule](data-model.md#existing-records) in `src/eshopi_agent/worker/openai_email_reply.py` and `src/eshopi_agent/worker/email_reply_repository.py`. Implement deterministic shortening, bounds, no-change fallback and span clearing on literal edit in `src/eshopi_agent/bot/email_reply_repository.py`. Test that shortening preserves substantive text and works under the revision fence in `tests/test_conversational_email_replies.py`. (FR-004, FR-005, FR-007, FR-009, SC-002)

## Phase 5 - US3 Manage drafts and confirm sends (P1)

**Independent test** — Use inline controls on a seeded draft. Verify that controls
from an old revision fail, direct confirmation queues once, and early revocation
blocks SMTP submission. Keep exact Feature 010 commands available.

- [X] T020 [P] [US3] Test callback routing, text/button parity and safe fallback in `tests/test_telegram_reply_controls.py`. Cover verified message binding, foreign bot/chat/actor, tampering, expiry, replay, inactive controls when posting is unverified and stale revision rejection. (FR-005, FR-006, FR-007, FR-009, SC-003, SC-004)
- [X] T021 [P] [US3] Test contextual approval and delivery in `tests/test_conversational_reply_flow.py`. Cover direct private confirmation, exact content and thread, restart, one queue entry across preview races, separate deadlines, discarded drafts, revoked authorization before SMTP DATA and legacy commands. (FR-006, FR-007, FR-008, FR-010, FR-011, SC-004, SC-005)
- [X] T022 [US3] Build localized inline actions in `src/eshopi_agent/bot/result_notifications.py` and `src/eshopi_agent/bot/conversation_context_repository.py`. Implement [view action bindings](data-model.md#conversation_views) for `conversation_views.actions` and `conversation_views.message_id`. Present controls for ready results and interactive review views. (FR-001, FR-004, FR-006, FR-007)
- [X] T023 [US3] Accept scoped callback updates in `src/eshopi_agent/bot/runtime.py` and handle them in `src/eshopi_agent/bot/conversational_email_replies.py`. Authenticate the clicker and its originating private Bot message, validate the token and current target, then call the same typed operation used by text. (FR-005, FR-006, FR-007, FR-009)
- [X] T024 [US3] Route contextual send and discard in `src/eshopi_agent/bot/task_confirmation.py`, `src/eshopi_agent/bot/task_management.py` and `src/eshopi_agent/bot/email_reply_repository.py`. Recheck the exact revision and live grants at confirmation, keep signed direct `/confirm` semantics and retain the independent legacy discard path. Use the existing SMTP queue and deadlines in `src/eshopi_agent/bot/outbound_email_repository.py`. (FR-006, FR-007, FR-008, FR-010, SC-004, SC-005)

## Phase 6 - Documentation and verification

- [X] T025 [P] Update usage and rollout guidance in `README.md`, `docs/current-functionality.md` and `specs/011-conversational-result-delivery/quickstart.md`. Verify examples, legacy fallback, role configuration, localization and safe uncertainty handling. (FR-001, FR-004, FR-007, FR-010, FR-011)
- [X] T026 Run the complete pinned harness in `.github/workflows/quality.yml` and disposable PostgreSQL suite in `README.md`. Review staged and unstaged changes for disclosure and record test outcomes in `specs/011-conversational-result-delivery/quickstart.md`. (FR-009, FR-010, FR-011, SC-001, SC-002, SC-003, SC-004, SC-005)
- [ ] T027 Execute the operator E2E procedure when authorized test services are available. Record observed end-to-end results and pending cases in `specs/011-conversational-result-delivery/quickstart.md`. (FR-011, SC-001, SC-002, SC-005)

## Dependencies and execution order

- Phase 1 precedes the foundation. T002 and T003 can run together. Apply the migration
  and role grants before running the integrated configuration and workflow tests.
- US1 follows the foundation. T007 and T008 can run together. T009 and T010 prepare
  the data needed by T011 through T013. US1 can be demonstrated with the existing
  Feature 010 commands.
- US2 builds on durable result views from US1. T014 and T015 can run together. T016
  through T019 deliver persistent selection, parsing and typed revision operations.
- US3 uses the stores and typed actions from US1 and US2. T020 and T021 can run
  together. Integrate the callback and confirmation path after views can be bound.
- Run final verification after all three stories are integrated. The independent
  story tests can use seeded views and drafts for focused checks.

## Implementation strategy

Start with automatic results for existing Feature 010 requests. Add bilingual
context and typed draft actions next. Finish with inline controls and the existing
confirmation handoff. Release review follows the automated and applicable live checks.
