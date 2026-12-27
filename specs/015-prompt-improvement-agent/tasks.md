---
description: "Implementation tasks for Feature 015, Prompt Improvement Agent"
---

# Tasks: Prompt Improvement Agent

**Branch** `015-prompt-improvement-agent`

**Status** Approved, implemented, and verified locally.

**Inputs** [Specification](spec.md), [plan](plan.md), [research](research.md), [data model](data-model.md), [operator contract](contracts/prompt-improvement.md), [verification guide](quickstart.md)

All three P1 stories form the approved MVP. `[P]` marks tasks that can run concurrently in their phase after prerequisites are met. Write story tests first and verify that they fail for the intended missing behavior. Planned file paths are relative to the repository root.

## Phase 1 — Setup

- [X] T001 Verify the locked environment in `pyproject.toml` and `uv.lock`. Use the disposable PostgreSQL setup in `docs/e2e-test-plan.md` and run the existing baseline tests in `tests/test_prompt_ops.py`, `tests/test_prompt_eval.py`, `tests/test_prompt_activation.py`, and `tests/test_email_reply_feedback.py` (SC-001–SC-005).

## Phase 2 — Shared foundation

- [X] T002 [P] Add the owner-only migration after `0012_prompt_versions_evals` in `alembic/versions/0013_prompt_improvement.py`. Enforce the ORM constraints documented in [data-model.md, Improvement request](data-model.md#improvement-request) for the request UUID, actor, capability, fixed operation, start and optional finish timestamps, optional captured baseline version and activation, optional unique candidate link, optional baseline and candidate run UUIDs, stage, terminal outcome, and safe reason code. Keep application roles, credential operator, and PUBLIC outside the grants (FR-008).
- [X] T003 [P] Implement the improvement request row and owner-checked persistence in `src/eshopi_agent/shared/prompt_versions.py`. Follow [data-model.md, Improvement request](data-model.md#improvement-request) for the request UUID, actor, capability, operation, started and finished at, baseline version and activation, candidate version, baseline and candidate run UUIDs, stage, terminal outcome, and safe reason code. Persist the initial row before evidence access, capture the baseline pair together, commit candidate and run links with their records, and fence finalization by request and stage (FR-001, FR-002, FR-004, FR-005, FR-008).
- [X] T004 Verify clean and populated Feature 014 upgrades, owner-only access, an immutable candidate link, atomic rollback of candidate and run associations, and fenced terminal state in `tests/test_prompt_improvement.py` (SC-001, SC-003, SC-004).

## Phase 3 — User Story 1: Propose and evaluate one prompt change (P1)

**Independent test** Run the protected command for classification and reply with provider doubles. Verify candidate and reports, including the original-suite pass and extension correction, with zero activation transitions.

### Tests

- [X] T005 [P] [US1] Add command contract and proposal tests in `tests/test_prompt_improvement.py` for one candidate and one fresh pair per capability, reply drafting and AI revision, evidence from either source alone, zero calls on insufficient evidence, and no registration or evaluation for refused, invalid, unsafe, empty, or unchanged proposals. Assert safe output, exit statuses, and the 10-second and 512-token proposal bounds (SC-001).
- [X] T006 [P] [US1] Test reporting in `tests/test_prompt_improvement_recommendation.py` for a gain, a full-pass tie, a loss masked by more gains, a candidate safety failure, criterion-only changes, required missing verdicts, a stale activation, and mismatched datasets, checks, and models. Add a regression with two observed authorized themes and only one reviewed case association in the selected revision. Assert the other theme is reported as uncovered even when both prompts pass every case and zero transitions occur. Assert revision identities, counts, case and applicable criterion changes, and safe reasons (SC-002).
- [X] T007 [P] [US1] Add an end-to-end regression in `tests/test_prompt_improvement_regression.py`. Exercise an original reviewed suite the baseline passes, then a reviewed synthetic extension with a reviewed association to a permitted feedback theme. Run both prompts against that extension. Assert the baseline still passes original cases and fails the added case, the candidate corrects it without regression or safety failure, the report cites the case, and the activation ID stays unchanged. Test rejection of invalid associations, identity changes for added or edited associations, and preserved identities for legacy definitions (SC-005).

### Implementation

- [X] T008 [US1] Extend the authorized evidence selection in `src/eshopi_agent/prompt_improvement.py` and `src/eshopi_agent/shared/prompt_versions.py`. Read up to 100 recent matching rating keys and 10 matching reports in deterministic order. Apply [data-model.md, Evidence projection](data-model.md#evidence-projection) to `DraftFeedbackRow.draft_id`, `DraftFeedbackRow.draft_revision`, `DraftFeedbackRow.rating`, `DraftFeedbackRow.reason`, `DraftFeedbackRow.created_at`, `ReplyOperationRow.draft_id`, and `ReplyOperationRow.result_draft_revision`. Require the actual AI producer and exact baseline pin. Exclude reused drafts, manual revisions, ambiguous attribution, and missing pins. Separate feedback themes from scored Feature 014 failures and record evidence gaps. Start with the fail-closed authorization boundary completed in T018 (FR-002, FR-003).
- [X] T009 [US1] Reuse the tool-free generator in `src/eshopi_agent/bot/openai_llm.py` for one strictly validated addendum, retaining existing conversation behavior. Share protected text validation with `src/eshopi_agent/prompt_ops.py` and enforce scope, refusal, shape, unchanged-output, and time limits before registration in `src/eshopi_agent/prompt_improvement.py` (FR-004).
- [X] T010 [US1] Implement `Dataset.feedback_theme_cases` per [data-model.md, Reviewed feedback theme associations](data-model.md#reviewed-feedback-theme-associations) in `src/eshopi_agent/prompt_eval_cases.py`. Validate pairs and incorporate populated pairs into the revision identity while preserving existing identities for empty associations. Prepare the extended revision for the regression case. Require human review of the association and its synthetic input and independent review of expectations before publication. Keep the parent definition, existing checks and safety cases, and judge rubric (FR-005, SC-005).
- [X] T011 [US1] Reuse the evaluation entry point, persisted runs, and comparison from `src/eshopi_agent/prompt_ops.py` and `src/eshopi_agent/prompt_eval.py`. Run the captured baseline and registered candidate on the same verified full revision and model settings, within Feature 014 per-call limits and 24 cases, 48 calls, and 300 seconds per run. Prior reports inform proposals. Each compared result comes from a fresh run (FR-005).
- [X] T012 [US1] Implement recommendation and safe result rendering in `src/eshopi_agent/prompt_improvement.py`. Verify current activation and report counts, revisions, deltas, safety, and unavailable evidence. Compute `Recommendation.uncovered_feedback_themes` per [data-model.md, Reviewed feedback theme associations](data-model.md#reviewed-feedback-theme-associations) from the selected verified revision's pairs and still-authorized observed themes. Apply FR-006 to gains, ties, losses, and inconclusive results. Keep a recommendation separate from Feature 014 activation eligibility (FR-006).
- [X] T013 [US1] Wire the operator contract in `src/eshopi_agent/prompt_ops.py` and compose the bounded command in `src/eshopi_agent/prompt_improvement.py`. Integrate T018 and T019 before the CLI is usable. Enforce one capability, a verified dataset, applicable judge settings, explicit provider opt-in, existing owner context, the 97-call ceiling, and the 660-second work deadline. Emit one safe result with available identifiers and preserve existing command outputs (FR-001, FR-004–FR-008).

## Phase 4 — User Story 2: Review and explicitly decide whether to activate (P1)

**Independent test** Seed a registered candidate and controlled reports. Verify one eligible explicit activation and rejected attempts after safety failure, evidence mismatch, interruption, or a return to the same baseline version under a newer activation.

- [X] T014 [US2] Extend `tests/test_prompt_activation.py` to cover review with zero transitions, one authorized audited activation, unauthorized attempts, missing or different linked reports, candidate safety failure, stale activation after restoration to the same version even with a refreshed expected ID, and unchanged activation and restoration behavior for existing manually registered versions (SC-002, SC-003).
- [X] T015 [US2] Verify the finalized improvement association, exact evaluation pair, and captured activation inside Feature 014's existing capability lock in `src/eshopi_agent/shared/prompt_versions.py`. Preserve the existing capability, dataset, safety, and authorization checks, activation audit, and explicit restore path. Leave review and improvement without a transition call (FR-007, FR-008).

## Phase 5 — User Story 3: Keep improvement within existing evidence and permissions (P1)

**Independent test** Use scoped retained ratings, history with revoked or replaced grants, and private-data sentinels. Verify only eligible structured fields are projected, the command makes no production actions, and interrupted or unauthorized runs yield safe outcomes.

### Tests

### Tests

- [X] T016 [US3] Test historical feedback eligibility and isolation in `tests/test_prompt_improvement_regression.py`. Include superseded, expired, discarded, and handed-off ratings, pending cleanup, purged comments as unknown reasons, a retained predefined reason, lost attribution, and revoked, replaced, or foreign grants. Assert the query never reads comments or payloads and excluded content stays out of models, prompts, reports, and audit (SC-004).
- [X] T017 [US3] Exercise operator denials, provider opt-in and configuration failures, permission loss between stages, timeout, interruption after registration or the first evaluation, failed finalization, and zero production actions in `tests/test_prompt_improvement_safety.py`. Verify safe correlation, no calls beyond an authorization denial, and inactive candidates after failure (SC-004).

### Implementation

- [X] T018 [US3] Enforce metadata-only source authorization in `src/eshopi_agent/prompt_improvement.py` using `src/eshopi_agent/shared/email_reply_authorization.py`. Apply [data-model.md, Reply retention and Reply authorization](data-model.md#evidence-projection) to retained ratings with the exact original monitor and reply grants under the selected scope. Revalidate presence, attribution, and authority before consuming the projection, before registration, and before publication. Suppress invalidated aggregates and mark the request inconclusive if contributing eligibility is lost. Preserve existing source retention and grants (FR-001–FR-003, FR-008).
- [X] T019 [US3] Add provider and lifecycle guards in `src/eshopi_agent/prompt_ops.py`, `src/eshopi_agent/prompt_improvement.py`, and `src/eshopi_agent/prompt_eval.py`. Recheck the approved owner context and opt-in immediately before proposal, generation, and judge calls. Keep authorization transactions short, run with no tools or operational permissions, and make interruption cleanup separately bounded. Record safe failure and denial events and keep unfinished records ineligible. Preserve production authorization, output validation, reply approval, send confirmation, and recovery (FR-001, FR-003, FR-004, FR-008).

## Phase 6 — Documentation and verification

- [X] T020 Update `README.md` and `docs/current-functionality.md` with the protected operator workflow, reviewed dataset extensions, historical metadata eligibility, and separate explicit activation (FR-001, FR-003, FR-005–FR-008).
- [X] T021 Run the locked lint, format, type, unit, and disposable PostgreSQL checks in `specs/015-prompt-improvement-agent/quickstart.md`. Record observed evidence for SC-001 through SC-005 and identify any checks unable to run. Keep optional live provider smoke within explicit authorization (SC-001–SC-005).

## Dependencies and parallel examples

- T001 precedes the foundation. T002 and T003 can run in parallel in distinct files. T004 checks the combined foundation.
- After the foundation, T005–T007 can be written in parallel. US1 can be checked with authorized provider doubles. Write T016 and T017 before T018 and T019. T008 may be drafted against a fail-closed boundary and depends on T018 for its completed behavior. T013 depends on T008–T012, T018, and T019.
- US2 can be verified with seeded associations after the foundation. Run T014 before T015. Its activation integration can proceed while US1 tests are drafted in separate files. Coordinate edits in `src/eshopi_agent/shared/prompt_versions.py`.
- US3 can be checked with seeded records and provider doubles. Run the end-to-end privacy and interruption tests after T013 is wired. Coordinate the shared CLI and evaluator edits across US1 and US3.
- T020 and T021 follow the completed stories.

## Implementation strategy

Build the owner-only foundation first. Verify the paired comparison with doubles while building the scoped evidence and provider guards. Verify the explicit activation gate with seeded reports, then integrate and verify all three stories on the disposable database. Release requires all three stories and accepted evidence from the verification guide. Human review is required before merge.
