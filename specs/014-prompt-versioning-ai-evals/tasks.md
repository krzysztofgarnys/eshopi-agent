---
description: "Implementation tasks for Feature 014, Prompt Versioning & AI Evals"
---

# Tasks: Prompt Versioning & AI Evals

**Input**: [Specification](spec.md), [approved plan](plan.md), [research](research.md),
[data model](data-model.md), [operator contract](contracts/prompt-ops.md), and
[verification guide](quickstart.md).

**Status**: Approved scope implemented locally. Final QA evidence is tracked in the verification guide.

**Format**: `[ID] [P?] [Story?] Description`. `[P]` identifies independent work
with separate file ownership after its stated prerequisites.

## Phase 1: Setup

- [X] T001 Verify the locked toolchain and a disposable Feature 013 database baseline using `README.md`, `pyproject.toml`, `uv.lock`, and `tests/test_email_reply_feedback.py`. Confirm the migration head is `0011_execution_feedback` and note any pre-existing failures. (FR-002, FR-009, SC-001, SC-005)

## Phase 2: Foundation

- [X] T002 Add PostgreSQL tests in `tests/test_prompt_version_persistence.py` for clean and populated upgrades, exact seed instructions, one active revision per capability, constrained associations, immutable history, retained legacy rows, and actual owner, Worker, Bot, credential-operator and PUBLIC access. (FR-001, FR-002, FR-008, FR-009, SC-001, SC-005)
- [X] T003 Add the migration `alembic/versions/0012_prompt_versions_evals.py` and mappings in `src/eshopi_agent/shared/prompt_versions.py`, `src/eshopi_agent/shared/rows.py`, and `src/eshopi_agent/shared/email_reply.py`. Seed both exact existing instructions and initial activations, expose the active-version projection, and register all mappings with the existing Alembic metadata. Enforce [email_prompt_versions.ID, email_prompt_versions.capability, email_prompt_versions.version label, email_prompt_versions.instruction text, email_prompt_versions.creation time, email_prompt_versions.administrative actor](data-model.md#production-prompts-and-execution-evidence), [email_classifications.prompt_version_id](data-model.md#production-prompts-and-execution-evidence), [email_reply_operations.prompt_version_id](data-model.md#production-prompts-and-execution-evidence), and [email_prompt_activations.activation ID, email_prompt_activations.capability, email_prompt_activations.previous and selected version IDs, email_prompt_activations.action, email_prompt_activations.actor, email_prompt_activations.transition_recorded_at, email_prompt_activations.baseline/candidate run IDs](data-model.md#production-prompts-and-execution-evidence). Add [email_prompt_evaluation_runs.run ID, email_prompt_evaluation_runs.actor, email_prompt_evaluation_runs.capability, email_prompt_evaluation_runs.tested prompt version, email_prompt_evaluation_runs.dataset_revision_id, email_prompt_evaluation_runs.check revision, email_prompt_evaluation_runs.configured generation model and judge model, email_prompt_evaluation_runs.judge_prompt_revision_id, email_prompt_evaluation_runs.observed model IDs, email_prompt_evaluation_runs.timestamps, email_prompt_evaluation_runs.state, email_prompt_evaluation_runs.case results](data-model.md#evaluation-definitions-and-runs). (FR-001, FR-002, FR-005, FR-008, SC-001, SC-004)
- [X] T004 Update `docs/credential-store-grants.sql` and the migration in `alembic/versions/0012_prompt_versions_evals.py` for Worker read access to versions and the active projection, plus Worker update access to [email_reply_operations.prompt_version_id](data-model.md#production-prompts-and-execution-evidence). Preserve existing grants on other data, and verify application roles and PUBLIC cannot mutate versions, reports, or activations. (FR-001, FR-002, FR-008, FR-009, SC-005)

## Phase 3: User Story 1 - Trace the prompt used for an email operation (P1)

**Independent test**: Run classification and drafting on the seed versions, then
change the active versions in a disposable fixture and restart. Inspect old, in-flight,
retried, and newly selected records.

### Tests

- [X] T005 [P] [US1] Extend `tests/test_email_classification_repository.py`, `tests/test_email_classification_recovery.py`, and `tests/test_openai_email_classification.py` for baseline request parity, stale and revoked claims, missing selection, retry/deferral across activation and restart, and retained safe model and timing observations. (FR-001, FR-002, FR-009, SC-001, SC-005)
- [X] T006 [P] [US1] Extend `tests/test_email_reply_operations.py` and `tests/test_openai_email_reply.py` for byte-equivalent baseline and conditional language/question handling, discovery and preselection failures, stale claims, independent regeneration, post-selection denial, and interrupted dispatch without replay. (FR-001, FR-002, FR-009, SC-001, SC-005)

### Implementation

- [X] T007 [P] [US1] Pin or reuse [email_classifications.prompt_version_id](data-model.md#production-prompts-and-execution-evidence) under the existing submit fence in `src/eshopi_agent/worker/repository.py` and `src/eshopi_agent/worker/email_work_repository.py`. Pass committed instructions through `src/eshopi_agent/worker/email_classification.py` to `src/eshopi_agent/worker/openai_email_classification.py`. Take the existing safe failure path if selection is unavailable and preserve retry, uncertainty, and observation behavior. (FR-001, FR-002, FR-009, SC-001)
- [X] T008 [P] [US1] Pin [email_reply_operations.prompt_version_id](data-model.md#production-prompts-and-execution-evidence) alongside [email_reply_operations.model_dispatched_at](data-model.md#production-prompts-and-execution-evidence) under the existing dispatch fence in `src/eshopi_agent/worker/email_reply_repository.py`. Pass committed instructions through `src/eshopi_agent/worker/email_reply_service.py` to `src/eshopi_agent/worker/openai_email_reply.py`. Preserve rendering, authorization rechecks, and dispatched-operation recovery. (FR-001, FR-002, FR-009, SC-001, SC-005)

## Phase 4: User Story 2 - Compare a candidate with a baseline on reviewed examples (P2)

**Independent test**: Using seeded and registered versions in a disposable database,
evaluate both capabilities with provider doubles and compare paired reports without
activating either candidate.

### Tests

- [X] T009 [P] [US2] Test evaluated generation and strict judge results in `tests/test_prompt_eval.py`. Cover the classification labels and abstention, summary constraints, draft and AI revision, missing facts, adversarial cases, accepted paraphrases, separate correctness/completeness/relevance failures, safety-only and deterministic failure paths with zero judge calls, malformed/refused/incomplete verdicts, non-retryable uncertainty, and all call and time budgets. Verify the judge shares the client and key, takes the separate model, receives only synthetic inputs and rendered text, and keeps existing request privacy controls. Add SHA-256 regression vectors for stable canonical serialization, changed case or check definitions, and changed judge instructions or rubric. With each edited definition held under its old declared ID, verify zero provider calls. (FR-003, FR-004, FR-005, FR-006, SC-002, SC-005)
- [X] T010 [P] [US2] Cover `list`, `register`, `evaluate`, and `compare` in `tests/test_prompt_ops.py` and provider-only loading in `tests/test_prompt_eval_launcher.py`. Check role denial before external calls, strict options, stable report IDs and safe exit output, report IDs matching the verified dataset and judge identities, incomplete and interrupted reports, paired deltas, and ineligibility for distinct or missing required identities, and absence of live mailbox, Telegram, draft mutation, or outbound activity. Verify canonical and legacy protected Worker key loading without unrelated credentials or preflight. (FR-001, FR-003, FR-004, FR-005, FR-006, FR-007, SC-002, SC-003, SC-005)

### Implementation

- [X] T011 [P] [US2] Package reviewed cases and the separate versioned judge prompt in `src/eshopi_agent/prompt_eval_cases.py`. Reuse suitable cases from `tests/test_email_classification_evaluation.py` and `tests/test_openai_email_reply.py`. Implement [Packaged dataset revision.capability, Packaged dataset revision.SHA-256 revision ID, Packaged dataset revision.case IDs, Packaged dataset revision.deterministic check definitions and revision, Packaged dataset revision.safety-case designations, Packaged dataset revision.synthetic inputs, Packaged dataset revision.expected outcomes, Packaged dataset revision.verified reference facts, Packaged dataset revision.required answer points, Packaged dataset revision.relevant missing facts](data-model.md#evaluation-definitions-and-runs) and [Packaged judge prompt.SHA-256 revision, Packaged judge prompt.three-criterion rubric](data-model.md#evaluation-definitions-and-runs). Validate safety coverage and case definitions, and bind both packaged types to their SHA-256 IDs using [canonical serialization](data-model.md#content-identities). (FR-003, FR-004, FR-006, SC-002, SC-005)
- [X] T012 [P] [US2] Add `-EvalProviderOnly` to `scripts/setup-env.ps1` to project only the existing protected Worker provider key and generation model, including the legacy key fallback, with existing startup behavior and preflight preserved. Fail closed if settings are unavailable. (FR-004, FR-005, FR-006, FR-009, SC-005)
- [X] T013 [US2] Add outcome-aware evaluation calls and the judge method to `src/eshopi_agent/worker/openai_email_classification.py` and `src/eshopi_agent/worker/openai_email_reply.py`. Preserve production return behavior. Reuse the reply adapter's client and the [Packaged judge prompt.SHA-256 revision, Packaged judge prompt.three-criterion rubric](data-model.md#evaluation-definitions-and-runs). Parse exactly the three contract verdicts from one bounded judge call, preserve existing renderer and transport controls, and distinguish transport or runner failure from a scored generation outcome. (FR-004, FR-005, FR-006, FR-009, SC-002, SC-005)
- [X] T014 [US2] Implement on-demand evaluation in `src/eshopi_agent/prompt_eval.py` and report finalization in `src/eshopi_agent/shared/prompt_versions.py`. Verify required identities before provider calls, use only those verified definitions, and enforce run and call limits, deterministic checks and judge eligibility. Apply [email_prompt_evaluation_runs.dataset_revision_id, email_prompt_evaluation_runs.judge_prompt_revision_id, email_prompt_evaluation_runs.state, email_prompt_evaluation_runs.case results](data-model.md#evaluation-definitions-and-runs) and [Case result.case ID, Case result.typed outcome, Case result.deterministic safety and other check results, Case result.quality verdicts, Case result.reason codes, Case result.observed provider model IDs by stage](data-model.md#evaluation-definitions-and-runs). Persist only safe evidence, reject incompatible inputs before dispatch, and leave interrupted or otherwise incomplete runs ineligible. (FR-003, FR-004, FR-005, FR-006, SC-002, SC-005)
- [X] T015 [US2] Implement `list`, `register`, `evaluate`, and `compare` in `src/eshopi_agent/prompt_ops.py`. Check the existing authenticated database owner, only open the provider client for `evaluate`, and register reviewed instructions under [email_prompt_versions.capability, email_prompt_versions.version label, email_prompt_versions.instruction text, email_prompt_versions.administrative actor](data-model.md#production-prompts-and-execution-evidence). Require matching verified dataset and applicable judge prompt SHA-256 identities, check revisions, and effective generation and judge settings, reconcile settled case counts, and report unknown identities, safety failures, incomplete evidence, and criterion-level changes. (FR-001, FR-004, FR-005, FR-007, SC-002, SC-003, SC-005)

## Phase 5: User Story 3 - Manually activate or restore a prompt (P3)

**Independent test**: Seed compatible and incompatible reports in a disposable
database, exercise owner and non-owner commands, then activate and restore across
restart with contested and replayed requests.

### Tests

- [X] T016 [P] [US3] Extend `tests/test_prompt_ops.py` for activation and restoration options, owner denial, wrong capability, incomplete or stale comparison, missing or tampered packaged definitions at activation, failed candidate safety, invalid restore targets, and safe output and exit statuses. (FR-007, FR-008, FR-009, SC-003, SC-004)
- [X] T017 [P] [US3] Add `tests/test_prompt_activation.py` for durable actor and run-pair audit, database transition timestamps at insert after a lock wait, rollback leaving no audit row, exactly one concurrent transition, stale requests after changing away and back, duplicate and same-target requests, restart, capability isolation, retained historical pins and approvals, and zero transitions from comparison alone. (FR-001, FR-002, FR-008, FR-009, SC-001, SC-004, SC-005)

### Implementation

- [X] T018 [US3] Add activation and restoration transactions to `src/eshopi_agent/shared/prompt_versions.py`. Lock the seed row per capability, re-read the expected active entry, and revalidate the report pair, current baseline, candidate safety, and the packaged definitions and their SHA-256 identities in the transaction. Record database transition time when inserting the audit row after validation. Apply [email_prompt_activations.activation ID, email_prompt_activations.capability, email_prompt_activations.previous and selected version IDs, email_prompt_activations.action, email_prompt_activations.actor, email_prompt_activations.transition_recorded_at, email_prompt_activations.baseline/candidate run IDs](data-model.md#production-prompts-and-execution-evidence). Preserve prior history and allow restoration only from the same capability's active history. (FR-001, FR-007, FR-008, SC-003, SC-004)
- [X] T019 [US3] Add explicit `activate` and `restore` commands to `src/eshopi_agent/prompt_ops.py` using the contract's expected activation ID, actor authorization, and safe outcomes. Keep evaluation and comparison unable to activate prompts. (FR-008, FR-009, SC-004)

## Phase 6: Verification and operational documentation

- [X] T020 [P] Document rollout order, protected provider and database setup, judge model selection, dataset and judge prompt content identity and review workflow, and manual rollback in `README.md` and `docs/current-functionality.md`. Describe how permitted Feature 013 metadata can guide synthetic coverage without copying source material or treating feedback as labels. (FR-003, FR-004, FR-005, FR-008, FR-009, SC-005)
- [X] T021 Run the locked lint, format, type, unit, and disposable PostgreSQL checks from `specs/014-prompt-versioning-ai-evals/quickstart.md`. Verify classification, drafting, feedback, confirmation, and recovery regressions. Use a live synthetic smoke only with explicit authorization and record actual results or the reason it was omitted. Link safe evidence for all five outcomes from `specs/014-prompt-versioning-ai-evals/spec.md`. (FR-002, FR-005, FR-009, SC-001 through SC-005)

## Dependencies and execution order

- Foundation follows T001. T002 precedes the storage and grant changes in T003–T004.
- US1 follows the foundation. The classification and reply test tasks T005 and T006
  can run together. Their corresponding implementations T007 and T008 can run together.
- US2 follows provider instruction support in T007–T008. T009 and T010 can run together.
  T011 and T012 can run together. T013 follows T011, T014 follows T011 and T013,
  and T015 follows T012 and T014.
- US3 follows the run store and comparison in US2. T016 and T017 can run together.
  T018 precedes T019. T020 may proceed against the approved contract while T018–T019
  are in progress. T021 follows all feature and documentation work.

## Implementation strategy

Verify each increment separately. US1 delivers a baseline-parity and traceability
checkpoint, US2 adds synthetic scoring and comparison, and US3 adds operator
activation and restoration. The approved Feature 014 MVP includes all three stories
and their verification tasks.
