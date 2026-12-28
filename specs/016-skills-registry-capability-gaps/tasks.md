# Tasks: Skills Registry & Capability Gap Detection

**Branch**: `016-skills-registry-capability-gaps`

**Review status**: Specification and plan approved. Task list pending human review.

**Input**: [Specification](spec.md), [plan](plan.md), [research](research.md), [data model](data-model.md), [Telegram contract](contracts/telegram-capabilities.md), and [quickstart](quickstart.md).

**Format**: `[ID] [P?] [Story?] Description`. A `[P]` task can run with other indicated tasks after their prerequisites pass. Story labels refer to the approved specification. All tests below are future implementation tasks.

## Phase 1: Setup

- [ ] T001 Confirm the approved feature branch and clean implementation baseline, then record the applicable locked QA entry points from `README.md` and `.github/workflows/quality.yml`.
- [ ] T002 Record the baseline tool definitions and scope checks in `src/eshopi_agent/bot/tools.py` and `src/eshopi_agent/bot/task_tools.py`. Identify protected `# ##` comments using `AGENTS.md` and record their wording and logical context for the final audit.

## Phase 2: Foundational routing boundaries

- [ ] T003 [P] Establish regression cases for existing callback, feedback-anchor, and confirmation precedence in `tests/test_telegram_reply_controls.py` and `tests/test_telegram_bot.py`.
- [ ] T004 Identify the eligible insertion points in `src/eshopi_agent/bot/runtime.py` and `src/eshopi_agent/bot/task_management.py` using the existing private-chat authorization, verified `Origin` and task-mode gates. Keep those checks and business transactions as the only authority for execution.

## Phase 3: User Story 1 - Supported requests and blockers (P1)

**Independent test** - Submit supported, denied, configuration-blocked, ambiguous and failing requests. Observe existing workflow effects and distinct dispositions. No case should be passed to gap persistence.

- [ ] T005 [P] [US1] Write catalog projection tests in `tests/test_capabilities.py` for current implemented entries, duplicate identifiers, enabled and disabled entries, and separation of capability metadata from executable tool definitions.
- [ ] T006 [P] [US1] Extend `tests/test_task_management.py` with supported, denied, approval-required, configuration-blocked, unresolved-target, ambiguous, and execution-failure cases. Assert preservation of the known workflow path and existing fallback when the tool proposal is missing or invalid.
- [ ] T007 [US1] Project code-defined capabilities from the registration sources in `src/eshopi_agent/bot/task_tools.py`, `src/eshopi_agent/bot/tools.py`, `src/eshopi_agent/bot/email_reply_commands.py` and `src/eshopi_agent/bot/conversational_email_replies.py`. In `src/eshopi_agent/bot/capabilities.py`, use the [code-defined capability](data-model.md#code-defined-capability) fields `Code-defined capability.Capability ID`, `Code-defined capability.Label`, `Code-defined capability.Workflow references`, and `Code-defined capability.Configuration and approval`. Preserve the enabled executor tool definitions and keep Worker runtime out of Bot imports.
- [ ] T008 [US1] Route supported requests and distinguish verified configuration blockers from unclear input in `src/eshopi_agent/bot/task_management.py`. Keep actual permission, confirmation, target validation, and error handling with the existing workflows.
- [ ] T009 [US1] Run the US1 projection and disposition checks in `tests/test_capabilities.py` and `tests/test_task_management.py`. Verify that disabled skills have metadata without becoming executable tools.

## Phase 4: User Story 2 - Durable capability gaps (P1)

**Independent test** - Submit two equivalent clear unsupported requests, replay one, and restart. Observe two individual safe observations. Unknown, unsafe or inconclusive inputs leave the observation count unchanged. A failed or unverified write receives no saved confirmation.

- [ ] T010 [P] [US2] Add `tests/test_capability_gap_matching.py` for affirmative reviewed aliases, deterministic canonical labels, and conservative fallback for previously unknown categories, mixed intent, ordinary conversation, unsafe input, and aliases that overlap an implemented workflow.
- [ ] T011 [P] [US2] Add `tests/test_capability_gap_repository.py` to cover fresh and upgraded PostgreSQL schemas, restricted roles, full-scope isolation, replay across restart, concurrent duplicates, and distinct observations for equivalent requests.
- [ ] T012 [P] [US2] Add gap-write routing tests to `tests/test_capability_gap_ingress.py` for denied or forwarded updates, stale or invalid origins, known blockers, provider failure, and storage failure or ambiguous commit. Verify original request identity and safe saved versus unverified replies.
- [ ] T013 [US2] Implement the observation mapping in `src/eshopi_agent/persistence/conversation/capability_gaps.py` and one migration in `alembic/versions/0014_capability_gap_observations.py`. Register canonical metadata in `alembic/env.py`. Implement the [observation fields](data-model.md#capability-gap-observation) `Capability gap observation.actor_id`, `Capability gap observation.chat_id`, `Capability gap observation.bot_id`, `Capability gap observation.request_digest`, `Capability gap observation.capability_id`, `Capability gap observation.capability_description`, and `Capability gap observation.recorded_at`. Verify that existing grants remain intact and that the deployment procedure in `docs/credential-store-grants.sql` reapplies the same minimum privileges where applicable.
- [ ] T014 [US2] Implement the isolated scoped insert and commit outcome in `src/eshopi_agent/persistence/conversation/capability_gaps.py`, following [writes and reads](data-model.md#writes-and-reads). Use unique-key conflict handling for replay and preserve existing receipts. Return an unverified outcome after an ambiguous acknowledgment.
- [ ] T015 [US2] Implement conservative positive gap recognition in `src/eshopi_agent/bot/capabilities.py`, using the [observation fields](data-model.md#capability-gap-observation) `Capability gap observation.capability_id` and `Capability gap observation.capability_description` for the reviewed pair. Validate the pair before persistence. In `src/eshopi_agent/bot/task_management.py`, invoke it with the original validated origin after higher-priority routes and input checks. Unknown categories take the current fallback without creating a named observation.
- [ ] T016 [US2] Verify the matcher, ingress and disposable PostgreSQL tests in `tests/test_capability_gap_matching.py`, `tests/test_capability_gap_ingress.py` and `tests/test_capability_gap_repository.py`, including stable counts after replay and restart.

## Phase 5: User Story 3 - Telegram capability reports (P2)

**Independent test** - With enabled and disabled capabilities and seeded observations, use `/skills` and `/gaps` in the authorized private chat. Check exact grouped counts and empty or unavailable states. Both commands work with or without a configured provider and make zero LLM calls.

- [ ] T017 [P] [US3] Write `tests/test_capability_reports.py` for exact `/skills` and `/gaps` commands, zero LLM calls with a configured, disabled or unavailable provider, denied scopes, task-mode gating, safe rendering and message size bounds.
- [ ] T018 [P] [US3] Add fixtures for scoped grouped reads, replay counts, deterministic tie order and read failure in `tests/test_capability_gap_reporting.py`. Include two same-capability observations and an observation in a different scope.
- [ ] T019 [US3] Add the grouped read in `src/eshopi_agent/persistence/conversation/capability_gaps.py` using the [observation fields](data-model.md#capability-gap-observation) `Capability gap observation.actor_id`, `Capability gap observation.chat_id`, `Capability gap observation.bot_id`, and `Capability gap observation.capability_id`. Follow [writes and reads](data-model.md#writes-and-reads) for aggregation and ordering.
- [ ] T020 [US3] Wire exact read-only report commands in `src/eshopi_agent/bot/runtime.py` and render from trusted labels in `src/eshopi_agent/bot/capabilities.py`. Reuse scoped reporting and the existing Telegram send path. Keep both report paths outside model interpretation, including unavailable and empty states.
- [ ] T021 [US3] Run `tests/test_capability_reports.py` and `tests/test_capability_gap_reporting.py` to verify exact grouped counts, no cross-scope data, and no LLM or workflow calls from either command.

## Phase 6: Verification and documentation

- [ ] T022 [P] Update `README.md` and `docs/current-functionality.md` with the command contract, provider-free reporting, and the MVP limitation that previously unknown capability categories cannot be recorded as named gaps.
- [ ] T023 [P] Update `docs/architecture.md` and `docs/database-operation-inventory.md` with the catalog source, the scoped observation transaction owner, the reporting read, and safe breakpoint locations.
- [ ] T024 Compare the final application diff to `AGENTS.md` and the T002 baseline. Verify `# ##` comment wording and logical context, authorization checks, existing transaction owners and execution order, and Bot/Worker import isolation in `tests/test_packaging.py`. Include existing SMTP, reply, task confirmation, and scheduler regressions.
- [ ] T025 Run the locked QA suite from `README.md` and `.github/workflows/quality.yml`, the marked PostgreSQL suite on a disposable database, and the feature [quickstart](quickstart.md). Record verified automated and manual evidence separately.

## Dependencies and execution order

- Setup precedes the foundational routing work. US1 completes after the routing boundary is understood.
- US2 uses the US1 projection and eligibility checks. Its matcher tests, PostgreSQL tests and ingress tests can be written independently. The schema precedes inserts, and inserts precede runtime wiring.
- US3 uses the US1 projection and US2 observation schema. It can test report rendering with seeded rows before exercising live capture. The grouped read precedes command wiring.
- Finish all three stories before final QA. Operator documentation and the database inventory may be updated in parallel after the command and transaction contracts stabilize.

## Parallel examples

| Story | Independent tasks |
| --- | --- |
| US1 | T005 catalog tests and T006 disposition tests |
| US2 | T010 matcher tests, T011 repository tests and T012 ingress tests |
| US3 | T017 Telegram command tests and T018 database aggregation tests |

## Implementation strategy

Build US1 as the first verifiable increment and preserve existing task behavior. Add the US2 ledger next, then US3 read-only reports. The approved Feature 016 MVP includes all three stories and uses the reviewed gap vocabulary. Review each checkpoint with its automated evidence before proceeding to the next.

| Requirement coverage | Tasks |
| --- | --- |
| FR-001–004, SC-001–002 | T005–T009 |
| FR-005–007, FR-009, SC-002–003, SC-005 | T010–T016 |
| FR-008, SC-004–005 | T017–T021 |
| Compatibility and release evidence for all requirements | T022–T025 |
