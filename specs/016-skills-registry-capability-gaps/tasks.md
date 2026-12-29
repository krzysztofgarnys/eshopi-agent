# Tasks: Skills Registry & Capability Gap Detection

**Branch**: `016-skills-registry-capability-gaps`

**Review status**: Specification, plan and task list approved. Implementation and automated QA complete. Original manual E2E outcomes are recorded in the quickstart. The 2026-12-29 initial run was partial. The targeted correction rerun passed. The project owner approved the final implementation and the fresh-scope waiver. Final recommendation is GO subject to required CI.

**Input**: [Specification](spec.md), [plan](plan.md), [research](research.md), [data model](data-model.md), [Telegram contract](contracts/telegram-capabilities.md), and [quickstart](quickstart.md).

**Format**: `[ID] [P?] [Story?] Description`. A `[P]` task can run with other indicated tasks after their prerequisites pass. Story labels refer to the approved specification. The quickstart records automated results and pending manual checks separately.

## Phase 1: Setup

- [x] T001 Confirm the approved feature branch and clean implementation baseline, then record the applicable locked QA entry points from `README.md` and `.github/workflows/quality.yml`.
- [x] T002 Record the baseline tool definitions and scope checks in `src/eshopi_agent/bot/tools.py` and `src/eshopi_agent/bot/task_tools.py`. Identify protected `# ##` comments using `AGENTS.md` and record their wording and logical context for the final audit.

## Phase 2: Foundational routing boundaries

- [x] T003 [P] Establish regression cases for existing callback, feedback-anchor, and confirmation precedence in `tests/test_telegram_reply_controls.py` and `tests/test_telegram_bot.py`.
- [x] T004 Identify the eligible insertion points in `src/eshopi_agent/bot/runtime.py` and `src/eshopi_agent/bot/task_management.py` using the existing private-chat authorization, verified `Origin` and task-mode gates. Keep those checks and business transactions as the only authority for execution.

## Phase 3: User Story 1 - Supported requests and blockers (P1)

**Independent test** - Submit supported, denied, configuration-blocked, ambiguous and failing requests. Observe existing workflow effects and distinct dispositions. No case should be passed to gap persistence.

- [x] T005 [P] [US1] Write catalog projection tests in `tests/test_capabilities.py` for current implemented entries, duplicate identifiers, enabled and disabled entries, and separation of capability metadata from executable tool definitions.
- [x] T006 [P] [US1] Extend `tests/test_task_management.py` with supported, denied, approval-required, configuration-blocked, unresolved-target, ambiguous, and execution-failure cases. Assert preservation of the known workflow path and existing fallback when the tool proposal is missing or invalid.
- [x] T007 [US1] Project code-defined capabilities from the registration sources in `src/eshopi_agent/bot/task_tools.py`, `src/eshopi_agent/bot/tools.py`, `src/eshopi_agent/bot/email_reply_commands.py` and `src/eshopi_agent/bot/conversational_email_replies.py`. In `src/eshopi_agent/bot/capabilities.py`, use the [code-defined capability](data-model.md#code-defined-capability) fields `Code-defined capability.Capability ID`, `Code-defined capability.Label`, `Code-defined capability.Workflow references`, and `Code-defined capability.Configuration and approval`. Preserve the enabled executor tool definitions and keep Worker runtime out of Bot imports.
- [x] T008 [US1] Route supported requests and distinguish verified configuration blockers from unclear input in `src/eshopi_agent/bot/task_management.py`. Keep actual permission, confirmation, target validation, and error handling with the existing workflows.
- [x] T009 [US1] Run the US1 projection and disposition checks in `tests/test_capabilities.py` and `tests/test_task_management.py`. Verify that disabled skills have metadata without becoming executable tools.

## Phase 4: User Story 2 - Durable capability gaps (P1)

**Independent test** - Submit two equivalent clear unsupported requests, replay one, and restart. Observe two individual safe observations. Unknown, unsafe or inconclusive inputs leave the observation count unchanged. A failed or unverified write receives no saved confirmation.

- [x] T010 [P] [US2] Add `tests/test_capability_gap_matching.py` for affirmative reviewed aliases, deterministic canonical labels, and conservative fallback for previously unknown categories, mixed intent, ordinary conversation, unsafe input, and aliases that overlap an implemented workflow.
- [x] T011 [P] [US2] Add `tests/test_capability_gap_repository.py` to cover fresh and upgraded PostgreSQL schemas, restricted roles, full-scope isolation, replay across restart, concurrent duplicates, and distinct observations for equivalent requests.
- [x] T012 [P] [US2] Add gap-write routing tests to `tests/test_capability_gap_ingress.py` for denied or forwarded updates, stale or invalid origins, known blockers, provider failure, and storage failure or ambiguous commit. Verify original request identity and safe saved versus unverified replies.
- [x] T013 [US2] Implement the observation mapping in `src/eshopi_agent/persistence/conversation/capability_gaps.py` and one migration in `alembic/versions/0014_capability_gap_observations.py`. Register canonical metadata in `alembic/env.py`. Implement the [observation fields](data-model.md#capability-gap-observation) `Capability gap observation.actor_id`, `Capability gap observation.chat_id`, `Capability gap observation.bot_id`, `Capability gap observation.request_digest`, `Capability gap observation.capability_id`, `Capability gap observation.capability_description`, and `Capability gap observation.recorded_at`. Verify that existing grants remain intact and that the deployment procedure in `docs/credential-store-grants.sql` reapplies the same minimum privileges where applicable.
- [x] T014 [US2] Implement the isolated scoped insert and commit outcome in `src/eshopi_agent/persistence/conversation/capability_gaps.py`, following [writes and reads](data-model.md#writes-and-reads). Use unique-key conflict handling for replay and preserve existing receipts. Return an unverified outcome after an ambiguous acknowledgment.
- [x] T015 [US2] Implement conservative positive gap recognition in `src/eshopi_agent/bot/capabilities.py`, using the [observation fields](data-model.md#capability-gap-observation) `Capability gap observation.capability_id` and `Capability gap observation.capability_description` for the reviewed pair. Validate the pair before persistence. In `src/eshopi_agent/bot/task_management.py`, invoke it with the original validated origin after higher-priority routes and input checks. Unknown categories take the current fallback without creating a named observation.
- [x] T016 [US2] Verify the matcher, ingress and disposable PostgreSQL tests in `tests/test_capability_gap_matching.py`, `tests/test_capability_gap_ingress.py` and `tests/test_capability_gap_repository.py`, including stable counts after replay and restart.

## Phase 5: User Story 3 - Telegram capability reports (P2)

**Independent test** - With enabled and disabled capabilities and seeded observations, use `/skills` and `/gaps` in the authorized private chat. Check exact grouped counts and empty or unavailable states. Both commands work with or without a configured provider and make zero LLM calls.

- [x] T017 [P] [US3] Write `tests/test_capability_reports.py` for exact `/skills` and `/gaps` commands, zero LLM calls with a configured, disabled or unavailable provider, denied scopes, task-mode gating, safe rendering and message size bounds.
- [x] T018 [P] [US3] Add fixtures for scoped grouped reads, replay counts, deterministic tie order and read failure in `tests/test_capability_gap_reporting.py`. Include two same-capability observations and an observation in a different scope.
- [x] T019 [US3] Add the grouped read in `src/eshopi_agent/persistence/conversation/capability_gaps.py` using the [observation fields](data-model.md#capability-gap-observation) `Capability gap observation.actor_id`, `Capability gap observation.chat_id`, `Capability gap observation.bot_id`, and `Capability gap observation.capability_id`. Follow [writes and reads](data-model.md#writes-and-reads) for aggregation and ordering.
- [x] T020 [US3] Wire exact read-only report commands in `src/eshopi_agent/bot/runtime.py` and render from trusted labels in `src/eshopi_agent/bot/capabilities.py`. Reuse scoped reporting and the existing Telegram send path. Keep both report paths outside model interpretation, including unavailable and empty states.
- [x] T021 [US3] Run `tests/test_capability_reports.py` and `tests/test_capability_gap_reporting.py` to verify exact grouped counts, no cross-scope data, and no LLM or workflow calls from either command.

## Phase 6: Verification and documentation

- [x] T022 [P] Update `README.md` and `docs/current-functionality.md` with the command contract, provider-free reporting, and the MVP limitation that previously unknown capability categories cannot be recorded as named gaps.
- [x] T023 [P] Update `docs/architecture.md` and `docs/database-operation-inventory.md` with the catalog source, the scoped observation transaction owner, the reporting read, and safe breakpoint locations.
- [x] T024 Compare the final application diff to `AGENTS.md` and the T002 baseline. Verify `# ##` comment wording and logical context, authorization checks, existing transaction owners and execution order, and Bot/Worker import isolation in `tests/test_packaging.py`. Include existing SMTP, reply, task confirmation, and scheduler regressions.
- [x] T025 Run the locked QA suite from `README.md` and `.github/workflows/quality.yml`, the marked PostgreSQL suite on a disposable database, and the feature [quickstart](quickstart.md). Record verified automated and manual evidence separately.

T025 verification: locked automated QA and the disposable PostgreSQL suite passed. The operator subsequently confirmed manual E2E verification of persistence, aggregation and reporting. See the [verification record](quickstart.md#original-manual-e2e-result) for the scope of that evidence.

## Approved semantic extension tasks

- [x] T026 Replace exact gap aliases with one bilingual function-selection step and the complete implemented catalog. Gate untrusted proposals, source evidence, scope, TTL and safe compositional identifiers. Preserve operational routes and zero-call reports.
- [x] T027 Extend the dedicated scoped ledger transaction with migration 0015, preserve 0014 history and replay identity, and group only reviewed observations.
- [x] T028 Deliver deployment-owner list, approve, reject and merge commands with isolated privileges and idempotent decisions.
- [x] T029 Verify semantic dispositions, unsafe inputs, call budgets, replay, review, roles and migration compatibility. Run full locked QA and PostgreSQL tests.
- [x] T030 Update the product vision, operator documentation and Telegram/SQL/debugger walkthrough. Preserve marked comments and record verification limitations.

Verified results for T026–T030 are in the [semantic extension verification record](quickstart.md#semantic-extension-verification-record). See the [live observations and diagnostic replay](quickstart.md#manual-semantic-e2e-on-2026-12-29) for the recognition failures and limits of the reported evidence.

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

## Validation correction and final verification

- [x] T031 Fix transfer evidence and add fixed diagnostic codes with bilingual, contradictory and hypothetical regression cases.
- [x] T032 Run QA and document the rerun in the E2E guide. Final automated results were 379 default tests and 77 PostgreSQL integration tests, with Ruff and mypy passing. The [targeted live rerun](quickstart.md#manual-rerun-after-the-validation-correction) verified 11 final observations. Unexecuted manual checks remain NOT RUN.

## Final pre-merge review follow-up

- [x] T033 Add failing regressions for final review findings, tighten the write gate, bound optional hints, correct clean-install guidance and record full QA.

Follow-up QA passed 392 default tests and 77 PostgreSQL integration tests. See the [verification record](quickstart.md#earlier-pre-merge-review-follow-up-historical) for the automated evidence and live scope.

## Confirmed gap capture follow-up

- [x] T034 Reproduce the preview boundary and request-path hint dependency before replacing phrase-based capture. Verify signed confirmation, typed metadata, bilingual fixtures and replay.
- [x] T035 Record the complete automated QA results and the status of the fresh-scope Telegram merge check.

Confirmed capture QA passed 383 default tests and 78 PostgreSQL integration tests. The [December 29 live record](quickstart.md#confirmed-gap-capture-e2e-on-2026-12-29) verifies the confirmation flow on an existing ledger. The [fresh-scope merge check](quickstart.md#confirmed-gap-capture-merge-check) remains NOT RUN and is explicitly waived for this merge candidate. [Owner approval and residual risk](quickstart.md#human-approval-and-waiver)
