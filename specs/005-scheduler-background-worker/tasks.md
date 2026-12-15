# Tasks: Scheduler and Background Worker

**Design**: [Specification](spec.md), [plan](plan.md), [data model](data-model.md),
[scheduled reminder contract](contracts/scheduled-reminders.md), and [acceptance matrix](quickstart.md#automated-acceptance-matrix).

## Format

Use `[P]` for tasks that can proceed independently after shared prerequisites. Story tasks
carry `[US1]`, `[US2]`, or `[US3]`. File paths are relative to the repository root.
Requirement and success criterion references refer to [spec.md](spec.md).

## Phase 1: Setup (Shared Infrastructure)

- [X] T001 Extend the disposable PostgreSQL test fixture in `tests/test_scheduled_repository.py` to apply the existing Alembic chain on an isolated test database or schema, open independent connections, and support deterministic coordination without reading operator credentials (FR-005, FR-006, FR-007, SC-002, SC-003).

## Phase 2: Foundational (Blocking Prerequisites)

- [X] T002 Add migration tests in `tests/test_scheduled_repository.py` that upgrade from Feature 004, preserve an enabled reminder and its mutation receipt without granting delivery, and verify uniqueness, nullability, and history survival after deletion (FR-002, FR-004, FR-005, FR-006, SC-002, SC-003).
- [X] T003 Add the cursor and reminder grant schema in `src/eshopi_agent/bot/task_repository.py` and `alembic/versions/0002_scheduled_reminders.py`. Follow [data-model.md](data-model.md#task) for `Task.next_due_at` and [data-model.md](data-model.md#deliverygrant) for `DeliveryGrant.task_id`, `DeliveryGrant.id`, `DeliveryGrant.actor_id`, `DeliveryGrant.bot_id`, `DeliveryGrant.chat_id`, `DeliveryGrant.action`, `DeliveryGrant.authorized_at`, `DeliveryGrant.held_at`, and `DeliveryGrant.hold_reason`. Reuse the current metadata and leave legacy reminders unscheduled (FR-002, FR-003, FR-004, SC-003).
- [X] T004 Add occurrence mapping, indexes and migration constraints in `src/eshopi_agent/worker/repository.py` and `alembic/versions/0002_scheduled_reminders.py`. Follow [data-model.md](data-model.md#scheduledoccurrence) for `ScheduledOccurrence.id`, `ScheduledOccurrence.task_id`, `ScheduledOccurrence.task_type`, `ScheduledOccurrence.grant_id`, `ScheduledOccurrence.actor_id`, `ScheduledOccurrence.due_at`, `ScheduledOccurrence.status`, `ScheduledOccurrence.claim_token`, `ScheduledOccurrence.claim_until`, `ScheduledOccurrence.ready_at`, `ScheduledOccurrence.updated_at`, and `ScheduledOccurrence.reason`. Enforce unique due identity and one open occurrence per task (FR-005, FR-006, FR-007, SC-002).
- [X] T005 Add attempt mapping and migration constraints in `src/eshopi_agent/worker/repository.py` and `alembic/versions/0002_scheduled_reminders.py`. Follow [data-model.md](data-model.md#executionattempt) for `ExecutionAttempt.occurrence_id`, `ExecutionAttempt.number`, `ExecutionAttempt.dispatch_token`, `ExecutionAttempt.started_at`, `ExecutionAttempt.status`, `ExecutionAttempt.finished_at`, `ExecutionAttempt.provider_reference`, and `ExecutionAttempt.reason`. Store typed outcome evidence only (FR-005, FR-006, FR-007, FR-008, SC-002, SC-004, SC-006).
- [X] T006 Add missed-summary mapping and migration constraints in `src/eshopi_agent/worker/repository.py` and `alembic/versions/0002_scheduled_reminders.py`. Follow [data-model.md](data-model.md#missedoccurrencesummary) for `MissedOccurrenceSummary.id`, `MissedOccurrenceSummary.task_id`, `MissedOccurrenceSummary.task_type`, `MissedOccurrenceSummary.grant_id`, `MissedOccurrenceSummary.kind`, `MissedOccurrenceSummary.first_due_at`, `MissedOccurrenceSummary.cutoff_at`, `MissedOccurrenceSummary.first_local_slot`, `MissedOccurrenceSummary.last_local_slot`, `MissedOccurrenceSummary.time_zone`, and `MissedOccurrenceSummary.recorded_at`. Retain compact evidence after task deletion (FR-005, FR-009, SC-002, SC-005).

## Phase 3: User Story 1 - Receive an authorized reminder on schedule (Priority: P1)

**Independent test**: Seed authorized definitions for the three schedule types. With polling
stopped and model access unavailable, dispatch the due reminders and verify their next due
times, durable outcomes, and unsupported-type behavior.

### Tests for User Story 1

- [X] T007 [US1] [P] [US1] Add clock-controlled unit tests in `tests/test_scheduling.py` for first and next interval, daily and weekly slots, UTC elapsed cadence, DST gaps and folds, exact lateness boundaries, direct fast-forward after a long outage, and finite calendar search (FR-002, FR-009, SC-001, SC-005).
- [X] T008 [US1] [P] [US1] Add registry contract tests in `tests/test_scheduled_execution.py` that run a test-only handler through the same scheduler and outcome path using test-owned persistence, and safely record an unregistered type without calling a sender. Assert that the scheduler only consumes timing and lifecycle data (FR-001, FR-005, FR-011, SC-001, SC-006).
- [X] T009 [US1] [P] [US1] Add worker-start and delivery contract cases in `tests/test_scheduled_worker.py` for protected settings, an independent send-only runtime, zero polling and model calls, single invocation after committed intent, missing credentials, and acknowledged delivery (FR-001, FR-003, FR-005, FR-010, SC-001, SC-003).
- [X] T010 [US1] [P] [US1] Add PostgreSQL materialization and claim tests in `tests/test_scheduled_repository.py` using independent connections and barriers. Verify one due record and cursor advance, a single claim and dispatch permit, rollback consistency, bounded pages, and type evidence after deletion (FR-002, FR-005, FR-006, FR-009, SC-001, SC-002, SC-005).

### Implementation for User Story 1

- [X] T011 [US1] Implement recurrence and bounded missed-slot calculations in `src/eshopi_agent/shared/scheduling.py`. Preserve the authorized cadence and DST rules without walking the number of missed slots (FR-002, FR-009, SC-001, SC-005).
- [X] T012 [US1] Define the bounded handler registry, provider-neutral classification results, and scheduling-to-execution boundary in `src/eshopi_agent/worker/execution.py`. Route by task type, reserve production registration for reminders, and handle an unknown type safely. Leave task-specific validation and external actions with their handlers (FR-001, FR-005, FR-011, SC-001, SC-006).
- [X] T013 [US1] Implement atomic materialization and cursor advancement in `src/eshopi_agent/worker/repository.py`. Select ordered due rows using bounded `FOR UPDATE SKIP LOCKED` passes, apply database time, enforce unique and open-occurrence constraints, and store the copied type and bounded missed summaries in the same transaction. Record an operator-visible hold if finite schedule search fails (FR-002, FR-005, FR-006, FR-009, FR-010, SC-001, SC-002, SC-005).
- [X] T014 [US1] Implement claim and pre-send dispatch transactions in `src/eshopi_agent/worker/repository.py`. Lock task, then grant, then occurrence and attempt. Recheck state, scope, token, expiry, and current timing before committing a unique intent. Record denial without opening an attempt. Require exact durable intent evidence before sending, including after an ambiguous commit. Fence outcome updates and close acknowledged delivery atomically (FR-003, FR-005, FR-006, FR-007, SC-001, SC-002, SC-003, SC-004).
- [X] T015 [US1] Implement the reminder handler and single bounded Telegram call in `src/eshopi_agent/worker/execution.py` and `src/eshopi_agent/worker/telegram_delivery.py`. Return typed success with the validated reference, terminal rejection, proved temporary non-delivery, or uncertainty. Disable implicit retries, omit raw provider responses from evidence, and keep uncertain work out of redispatch (FR-001, FR-003, FR-005, FR-007, FR-008, FR-011, SC-001, SC-004, SC-006).
- [X] T016 [US1] Wire the independent worker entry point and protected bot identity in `src/eshopi_agent/worker/runtime.py`. Start with one in-flight send per worker, use bounded polls and deadlines, and keep worker boot and delivery independent of the model and polling service (FR-001, FR-003, FR-010, SC-001, SC-005).

## Phase 4: User Story 2 - Keep control of scheduled delivery (Priority: P1)

**Independent test**: Confirm and revoke a reminder grant with the Telegram flow. Race a pending
dispatch against pause, deletion, or regrant. Verify denied sends and preserve old history.

### Tests for User Story 2

- [X] T017 [US2] [P] [US2] Extend the signed-preview contract cases in `tests/test_task_confirmation.py` for recurring action scope, exact schedule and task identity, wrong actor/bot/chat, expiry, tampering, and replay using the existing confirmation receipt. Verify previously saved tasks do not acquire grants by inference (FR-003, FR-004, SC-003).
- [X] T018 [US2] [P] [US2] Extend real PostgreSQL lifecycle tests in `tests/test_scheduled_repository.py` for atomic grant/cursor/receipt updates, pause and delete races versus the final authorization transaction, stale grants and claims, mismatched worker bot or recipient scope, holds, and resume without replay or cadence reset on an authorized no-op (FR-002, FR-003, FR-004, FR-005, FR-006, FR-007, SC-002, SC-003).
- [X] T019 [US2] [P] [US2] Add Telegram boundary cases in `tests/test_telegram_bot.py` for explicit consent wording, configured versus authorized or held states, unauthorized destination, verified short-lived confirmation, and continued delivery under the same active grant with no per-occurrence confirmation (FR-001, FR-003, FR-004, FR-010, SC-001, SC-003).

### Implementation for User Story 2

- [X] T020 [US2] Extend `src/eshopi_agent/shared/tasks.py`, `src/eshopi_agent/bot/task_tools.py`, and `src/eshopi_agent/bot/task_confirmation.py` to freeze exact recurring send scope in app-authored create and resume previews using trusted metadata and the existing signed confirmation. Permit an explicit grant for a previously enabled legacy reminder (FR-002, FR-003, FR-004, SC-003).
- [X] T021 [US2] Implement transactionally scoped grants and due cursors in `src/eshopi_agent/bot/task_repository.py`. Use the same task-first locks as dispatch. Revoke on pause or delete, cancel open work without in-flight intent, and preserve established cadence for an authorized, unheld no-op resume. Keep committed history across lifecycle changes (FR-002, FR-003, FR-004, FR-005, FR-006, FR-007, SC-002, SC-003).
- [X] T022 [US2] Wire preview, confirmation, and status wording in `src/eshopi_agent/bot/task_management.py` and `src/eshopi_agent/bot/runtime.py`. Show the authorization and hold distinctions without implying delivery. Keep confirmation on mutations and application authorization on every scheduled dispatch (FR-001, FR-003, FR-004, FR-010, SC-001, SC-003).

## Phase 5: User Story 3 - Recover without duplicating reminders (Priority: P1)

**Independent test**: Run simultaneous worker claims, crash at the dispatch boundaries, inject
confirmed temporary rejection and uncertain delivery, and restart to inspect safe recovery.

### Tests for User Story 3

- [X] T023 [US3] [P] [US3] Extend `tests/test_scheduled_repository.py` with PostgreSQL restart and race cases covering expired pre-dispatch claim takeover, pre- and post-commit failures, exact dispatch-token receipt verification, stale finalizers, simultaneous workers, fixed attempt caps, and independent reminder progress while a retry holds another task's later slots (FR-005, FR-006, FR-007, FR-008, FR-009, SC-002, SC-004, SC-005).
- [X] T024 [US3] [P] [US3] Extend `tests/test_scheduled_execution.py` with the delivery and retry matrix. Test structured rate limits inside and beyond the deadline, permanent rejection, transport failure, timeout, lost response, verified success, safe reference handling, and zero resend after uncertainty (FR-005, FR-007, FR-008, FR-011, SC-004, SC-006).
- [X] T025 [US3] [P] [US3] Extend `tests/test_scheduled_worker.py` for bounded recovery across more than one page, retry fairness, cooperative shutdown before and after the send boundary, and correlated logs with seeded content, credential, confirmation, and error sentinels. Verify persistent history contains only allowlisted metadata (FR-005, FR-007, FR-009, FR-010, SC-002, SC-005, SC-006).

### Implementation for User Story 3

- [X] T026 [US3] Complete durable recovery and claim fencing in `src/eshopi_agent/worker/repository.py`. Reclaim expired pre-dispatch work with a new token, resolve expired dispatch intents to a review outcome and task hold when evidence is unavailable, enforce retry time and attempt limits, and reject stale completion writes (FR-005, FR-006, FR-007, FR-008, FR-009, SC-002, SC-004, SC-005).
- [X] T027 [US3] Implement bounded retry timing and terminal outcomes in `src/eshopi_agent/worker/execution.py` and `src/eshopi_agent/worker/telegram_delivery.py`. Retry only proved temporary non-delivery under the original occurrence and deadline, respect the provider delay, reauthorize each attempt, and suppress unresolved sends. Keep outcome logic outside the scheduler and domain handler (FR-003, FR-005, FR-007, FR-008, FR-011, SC-003, SC-004, SC-006).
- [X] T028 [US3] Finish bounded recovery passes, cooperative shutdown, and correlated diagnostics in `src/eshopi_agent/worker/runtime.py`. Record the time, initiating actor, operation, and categorical result under the relevant task or occurrence identifier. Expose durable review reasons through protected operator records, with no business payload in history or logs. Verify holds require a later authorized resume and never replay the uncertain occurrence (FR-005, FR-007, FR-009, FR-010, SC-002, SC-004, SC-005, SC-006).

## Phase 6: Polish & Cross-Cutting Concerns

- [X] T029 [P] Update worker deployment, migration, configuration, and operating instructions in `README.md`, `docs/architecture.md`, and `specs/005-scheduler-background-worker/quickstart.md`. Cover polling independence, consent, hold review, history limits, identity rotation and pending manual smoke checks (FR-001, FR-003, FR-004, FR-005, FR-007, FR-009, FR-010, FR-011).
- [X] T030 Audit the scheduler and execution boundary in `src/eshopi_agent/shared/scheduling.py`, `src/eshopi_agent/worker/execution.py`, and `src/eshopi_agent/worker/repository.py`. Verify a test-only registration adds no scheduler logic, and review data retention against `specs/005-scheduler-background-worker/data-model.md`. Confirm the diff contains no learning, feedback, prompt-versioning, or evaluation infrastructure (FR-005, FR-010, FR-011, SC-006).
- [X] T031 Run the full locked QA workflow from `README.md`, including the existing PostgreSQL-marked job in `.github/workflows/quality.yml`. Record checks and limitations in `specs/005-scheduler-background-worker/quickstart.md` and link acceptance evidence from `specs/005-scheduler-background-worker/spec.md`. Leave unperformed manual validations pending (FR-005, FR-010, SC-001, SC-002, SC-003, SC-004, SC-005, SC-006).

## Dependencies & Execution Order

### Phase dependencies

- Setup T001 supplies real PostgreSQL fixtures to T002. Complete T003 through T006
  sequentially because they share a migration and persistence files.
- User Story 1 follows the foundation. T007 through T010 can proceed in parallel. T011
  and T012 supply scheduling and routing contracts before T013 through T016 integrate
  the worker. Use seeded explicit grants until User Story 2 wires user-facing authorization.
- User Story 2 follows User Story 1. T017 through T019 can proceed in parallel. T020
  precedes T021 and T022 so persistence and presentation use the approved consent shape.
- User Story 3 follows the same lifecycle and dispatch boundary. T023 through T025 can
  proceed in parallel. T026 supplies recovery transitions to T027 and T028.
- T029 can run alongside T030 once behavior is stable. T031 follows T029 and T030.

### Story dependency graph

`Setup → Foundation → US1 scheduled delivery → US2 lifecycle consent → US3 recovery and retries → final review`

### Parallel examples

- US1: T007 drives clock rules while T010 writes PostgreSQL coordination cases.
- US2: T017 verifies signed approval while T018 verifies durable lifecycle effects.
- US3: T023 exercises restart and claims while T024 and T025 cover transport and shutdown.

## Implementation Strategy

Build a seeded, authorized run first, integrate user-facing consent next, and complete failure
handling and operational validation before release. Each story can be demonstrated with the
listed fixture and expected evidence. All three stories are required for Feature 005.
Implementation begins only after explicit human authorization.
