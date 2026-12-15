# Tasks: Tool Calling and Task Management

## Format

Use `[P]` for tasks that can proceed independently after shared prerequisites. Story tasks
carry `[US1]`, `[US2]`, or `[US3]`. Paths are relative to the repository root.

## Phase 1: Setup (Shared Infrastructure)

- [X] T001 Pin compatible Pydantic, SQLAlchemy, Alembic, psycopg and tzdata; configure the default unit selection and postgres marker in `pyproject.toml`, refresh `uv.lock`, and verify locked setup (FR-010, SC-005).
- [X] T002 [P] Add loopback-bound PostgreSQL with a named volume and a healthcheck in `compose.yml`; add blank protected runtime and test configuration examples in `.env.example` (FR-003, FR-009, FR-010, SC-005).

## Phase 2: Foundational (Blocking Prerequisites)

- [X] T003 Add the async repository engine and session configuration with finite connect, lock and statement waits, redacted parameters and no SQL echo in `src/eshopi_agent/bot/task_repository.py`; wire protected CLI configuration and migration metadata in `alembic.ini` and `alembic/env.py` (FR-003, FR-007, FR-009).
- [X] T004 Implement the mapped task table and initial migration in `src/eshopi_agent/bot/task_repository.py` and `alembic/versions/0001_task_management.py`. Follow [data-model.md](data-model.md#task) for `Task.id`, `Task.owner_id`, `Task.task_type`, `Task.name`, `Task.reminder_text`, `Task.frequency`, `Task.interval_minutes`, `Task.weekday`, `Task.local_time`, `Task.time_zone`, and `Task.state` (FR-003, FR-012, SC-001).
- [X] T005 Extend the migration and mapping for `MutationReceipt.delivery_key` as specified in [data-model.md](data-model.md#mutationreceipt). Implement atomic receipt claim and mutation transaction, rollback, fresh-connection verification and a neutral replay outcome in `src/eshopi_agent/bot/task_repository.py` (FR-006, FR-007, FR-011, SC-002, SC-004).
- [X] T006 [P] Define task and outcome types, lifecycle and normalized schedule rules, and the narrow async storage interface in `src/eshopi_agent/shared/tasks.py` (FR-001–FR-004, FR-007, FR-012).
- [X] T007 [P] Define provider-neutral proposal types and map one bounded Responses request and function output with strict schemas, parallel calls disabled and no provider follow-up in `src/eshopi_agent/bot/llm.py` and `src/eshopi_agent/bot/openai_llm.py` (FR-008, FR-009).
- [X] T008 [P] Write executor contract tests in `tests/test_tools.py` for registry-owned effect metadata, unknown tools, invalid arguments, authorization denial, read execution without proof, and write denial without a matching app-verified proof. Use a disposable fake tool to check reuse without future integrations (FR-005, FR-008, FR-010, FR-011, FR-013, SC-003, SC-006).
- [X] T009 Implement the provider-neutral registry and executor in `src/eshopi_agent/bot/tools.py` using Pydantic validation, application authorization, read-only preparation, and matched confirmation proof for writes. Keep task, Telegram and provider code out of the executor (FR-005, FR-008, FR-011, FR-013, SC-003, SC-006).
- [X] T010 [P] Define confirmation regression cases in `tests/test_task_confirmation.py` for exact snapshot, verified origin, wrong actor/chat/bot/operation/target, malformed body, timestamp/expiry, copied or forwarded preview, tampering, process restart, and single use including failed execution (FR-005, FR-006, FR-009–FR-011, SC-002, SC-003, SC-005, SC-006).
- [X] T011 Implement signed bounded previews and consumable verification in `src/eshopi_agent/bot/task_confirmation.py`. Bind the exact canonical intent and metadata, validate before a write, and prune consumed identities only on the accepted confirmation path (FR-004–FR-006, FR-009, FR-011, SC-002, SC-003, SC-005, SC-006).
- [X] T012 Wire guarded task-mode orchestration in `src/eshopi_agent/bot/task_management.py`: a bounded proposal path can read or preview, and an exact confirmation path verifies before write dispatch and never calls the model. Render typed outcomes and emit correlated safe audit (FR-004–FR-009, FR-011, SC-003–SC-006).

## Phase 3: User Story 1 - Create and list recurring reminders (Priority: P1)

**Independent test**: Create all three schedule types through separate confirmed proposals.
Verify listing requires no confirmation, unconfirmed proposals make zero writes, and
confirmed definitions survive restart.

### Tests for User Story 1

- [X] T013 [P] [US1] Add create and list contract tests in `tests/test_task_tools.py` for interval minute/hour normalization, positivity and overflow, schedule-specific required and forbidden fields, invalid zone/time/weekday, missing details, pagination and truthful replies (FR-001, FR-004, FR-007, FR-008, FR-010–FR-012, SC-001, SC-003, SC-004, SC-006).
- [X] T014 [P] [US1] Add PostgreSQL-marked tests in `tests/test_task_repository.py` for Alembic, all schedule constraints, restart persistence, failed write rollback, concurrent duplicate receipt claims, replay of the original request and distinct original deliveries (FR-003, FR-006, FR-010–FR-012, SC-001, SC-002, SC-005, SC-006).

### Implementation for User Story 1

- [X] T015 [US1] Implement confirmed creation, owner-scoped listing and UUID cursor pagination in `src/eshopi_agent/bot/task_repository.py`; enforce task design invariants in `src/eshopi_agent/shared/tasks.py` and strict Pydantic schemas in `src/eshopi_agent/bot/task_tools.py` for interval, daily and weekly schedules (FR-001, FR-003, FR-004, FR-006, FR-008, FR-011, FR-012, SC-001–SC-003, SC-006).
- [X] T016 [US1] Register create as a write and list as a read in `src/eshopi_agent/bot/task_tools.py`. Show the exact normalized definition in the preview and render list and committed creation outcomes in `src/eshopi_agent/bot/task_management.py` (FR-001, FR-004, FR-007, FR-011, FR-012, SC-001, SC-004, SC-006).
- [X] T017 [US1] Wire settings, trusted identity, canonical original delivery key, message timestamp, original same-chat bot reply, `/confirm` route and resource cleanup in `src/eshopi_agent/bot/runtime.py`; preserve `/start`, disabled and conversational modes, and same-chat send checks (FR-001, FR-005, FR-006, FR-009, FR-011, SC-001–SC-003, SC-006).

## Phase 4: User Story 2 - Pause, resume, and delete an existing reminder (Priority: P1)

**Independent test**: Seed reminders, preview changes by name and UUID, confirm one exact
target at a time, and verify state before confirmation and after restart.

### Tests for User Story 2

- [X] T018 [P] [US2] Add lifecycle and selector tests in `tests/test_task_tools.py` for paused and enabled transitions, already-satisfied requests, missing/duplicate names, literal selector provenance, wrong-owner targets and delete outcomes. Confirming a preview must use the exact UUID even when the name becomes ambiguous (FR-002, FR-004, FR-005, FR-007, FR-010, FR-011, SC-001, SC-003, SC-004, SC-006).
- [X] T019 [P] [US2] Extend `tests/test_task_repository.py` for owner-scoped lookups, restart persistence, concurrent change consistency, missing-at-confirmation, physical delete and replay of the original create after deletion (FR-002, FR-003, FR-005, FR-006, FR-010, FR-011, SC-001, SC-002, SC-006).

### Implementation for User Story 2

- [X] T020 [US2] Add owner-scoped preview resolution, confirmed UUID lookup and row locking, pause/resume state changes and physical deletion in `src/eshopi_agent/bot/task_repository.py` and lifecycle validation in `src/eshopi_agent/shared/tasks.py` (FR-002–FR-007, FR-011, SC-001–SC-004, SC-006).
- [X] T021 [US2] Register pause, resume and delete as writes and enforce literal selectors for read-only preview preparation in `src/eshopi_agent/bot/task_tools.py`. Render exact-target previews and committed or safe failure outcomes in `src/eshopi_agent/bot/task_management.py` (FR-002, FR-004, FR-005, FR-007, FR-008, FR-011, SC-001, SC-003, SC-004, SC-006).

## Phase 5: User Story 3 - Confirm changes safely (Priority: P1)

**Independent test**: Exercise denied, ambiguous, replayed and expired confirmations and
provider misclassification. Confirm a fresh preview and check that one exact write succeeds.

### Tests for User Story 3

- [X] T022 [P] [US3] Extend `tests/test_openai_llm.py` for strict tool payloads, response demultiplexing, multiple calls, malformed output, timeouts, disabled provider storage, and no provider follow-up (FR-008–FR-010, SC-003, SC-005).
- [X] T023 [P] [US3] Add `tests/test_task_management.py` cases for questions, negation, mixed or ambiguous prompts, actual misclassification as a valid mutation, invalid parameters, denied context, unknown tools, secret and preview marker egress, ambiguous commit and recovery. Assert zero writes or confirmation consumption before explicit confirmation and zero model calls on the confirmation path (FR-004–FR-011, SC-002–SC-006).
- [X] T024 [P] [US3] Extend `tests/test_telegram_bot.py` for disabled and unauthorized paths, `/start`, exact same-chat confirmation and reply metadata, bare assent, copied/forwarded/expired previews, repeat confirmations and uncertain sends. Exercise the mocked walkthrough including immediate listing and all five operations (FR-001, FR-002, FR-005–FR-007, FR-009–FR-012, SC-001–SC-006).

### Implementation for User Story 3

- [X] T025 [US3] Complete fail-closed handling and safe fallback across `src/eshopi_agent/bot/task_management.py`, `src/eshopi_agent/bot/task_tools.py`, and `src/eshopi_agent/bot/openai_llm.py`; protect credentials and confirmation data and verify only committed application results can report success. Keep question and negation handling on the read-only proposal path (FR-004, FR-005, FR-007–FR-009, FR-011, SC-003–SC-006).
- [X] T026 [US3] Complete safe logging, feature-disabled behavior, and one checked Telegram send with link previews disabled for task replies in `src/eshopi_agent/bot/runtime.py`; leave uncertain sends for operator review (FR-005, FR-007, FR-009, FR-011, SC-003–SC-006).

## Phase 6: Polish & Cross-Cutting Concerns

- [X] T027 [P] Add an isolated PostgreSQL service, health check, disposable test URL and required marked test run to the existing `.github/workflows/quality.yml` workflow; keep the existing QA checks intact (FR-010, SC-005).
- [X] T028 [P] Update usage and deployment instructions in `README.md` and the feature boundary in `docs/architecture.md`. Cover local Compose, protected settings, migration, opt-in, supported schedules and exact confirmation (FR-003, FR-005, FR-007, FR-009–FR-012).
- [X] T029 Run the existing locked QA checks and PostgreSQL suite, verify the walkthrough and documentation examples, and link results and any operator smoke-test status in `specs/004-tool-calling-task-management/quickstart.md` for human review (FR-010, SC-001–SC-006).

## Dependencies & Execution Order

- Setup precedes the foundation. T004 follows T003 and T005 follows T004. T006 and T007 can
  proceed independently of schema work after setup. Agree on T006's storage contract before
  finishing T005. T008 precedes T009 and T010 precedes T011. T012 requires T005–T011.
- User Story 1 follows the foundation. Start T013 and T014 together, then deliver T015 through
  T017. These checks exercise a useful create-and-list slice.
- User Story 2 follows User Story 1's wiring. T018 and T019 are independent test work, then
  T020 and T021 build the lifecycle operations. Seeded fixtures allow independent verification.
- User Story 3 tests T022 through T024 can run in parallel after the interfaces settle.
  T025 and T026 complete the shared boundary. The confirmation invariant applies from the
  first story and is tested in the foundation.
- T027 and T028 can run independently after the story interfaces settle. T029 follows both
  and all three stories. Specification and implementation plan approval precede coding.

## Implementation Strategy

Deliver confirmed creation and immediate listing first, then confirmed lifecycle management and
negative-path acceptance. All three stories and five operations are required for Feature 004.
Apply human review before merge.
