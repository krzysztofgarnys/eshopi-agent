# Feature Specification: Prompt Versioning & AI Evals

**Feature Branch**: `014-prompt-versioning-ai-evals`

**Created**: 2026-12-21

**Status**: Specification approved, including the integrity and audit clarifications.

**Input**: Version, trace, evaluate, compare, and manually activate prompts for
email classification and AI reply generation. Use deterministic classification
and safety checks and a minimal LLM-as-a-judge for reply quality. Reuse existing
workflows and Feature 013 evidence.

## User Scenarios & Testing

### User Story 1 - Trace the prompt used for an email operation (Priority: P1)

As an operator, I want to identify the prompt revision that produced an outcome
so I can investigate regressions using the execution evidence I already have.

**Why this priority**: Attribution provides value from the first deployment,
including while the current prompts remain active.

**Independent Test**: Exercise both operations using the initial prompt versions.
Inspect their execution records after an activation, a retry, and a restart.

**Acceptance Scenarios**

1. **Given** an existing deployment, **when** Feature 014 is deployed with its
   initial versions, **then** the existing classification and reply prompts
   remain in use with the same model inputs, output rules, and authorization.
2. **Given** a classification or AI reply operation reaches model processing,
   **when** its Feature 013 evidence is inspected, **then** it identifies the
   immutable prompt version selected for that operation alongside the existing
   outcome and any available model, timing, safe error, and retry facts.
3. **Given** a classification has selected a prompt and awaits an existing
   authorized retry, **when** the active prompt changes and the worker restarts,
   **then** that retry uses the selected revision. A later operation making
   its first selection uses the active version for its own capability.
4. **Given** a historical record predates version tracking or an operation
   never selected a prompt, **when** its evidence is inspected, **then** the
   prompt version is absent. A selected version on a failed or uncertain
   outcome does not establish that the provider processed the request.

### User Story 2 - Compare a candidate with a baseline on reviewed examples (Priority: P2)

As an operator, I want to evaluate a manually authored candidate on the same
examples as a baseline so I can see which outcomes changed before deciding
whether to activate it.

**Why this priority**: A paired comparison gives reviewers specific regressions
and improvements to examine without using production mail as test data.

**Independent Test**: Run a baseline and candidate for each capability against
the same immutable dataset revision. Use controlled outcomes to exercise
improvements, regressions, invalid outputs, and incomplete evaluation.

**Acceptance Scenarios**

1. **Given** a reviewed, versioned dataset for a capability, **when** an
   authorized operator runs an evaluation for an identified prompt version,
   **then** the system automatically checks each case against its expected
   outcome and records a safe result. Deterministic checks cover all four
   classification categories, abstention, existing summary rules, and the
   safety cases for both capabilities.
2. **Given** negative ratings or behavioral signals from Feature 013 expose a
   recurring problem, **when** an operator prepares a regression case, **then**
   they can use the permitted metadata to choose the scenario and author a
   synthetic case with independently reviewed expectations.
3. **Given** completed runs for two versions of the same capability using the
   same dataset revision, checks, and applicable generation and judge settings,
   **when** an operator compares them, **then** the report shows pass counts by
   version, the case denominator, and case-level improvements, regressions, and unchanged
   results. Reply comparisons show the verdict for each quality criterion on
   both versions. Safety failures and quality failures are reported separately.
4. **Given** a run is incomplete, a case cannot be evaluated because of a
   provider or runner error, or evidence shows mismatched comparison inputs,
   **when** an operator requests a comparison, **then** the system identifies the
   problem and withholds an activation-eligible comparison.
5. **Given** a synthetic reply case with reviewed facts and a clear request,
   **when** an eligible reply is evaluated, **then** one model judgment returns
   separate verdicts for correctness, completeness, and relevance. An equivalent
   paraphrase can pass. An unsupported claim, omitted required point, or
   off-topic answer fails the applicable criterion. A judge pass cannot
   override a deterministic failure.

### User Story 3 - Manually activate or restore a prompt (Priority: P3)

As an authorized operator, I want to choose when a reviewed prompt takes effect
and restore an earlier approved version if needed.

**Why this priority**: Evaluation informs deployment while the operator retains
control over production behavior.

**Independent Test**: Evaluate a candidate, attempt activation without authority
and with incomplete or stale evidence, then activate it and restore the
previously active version. Check both capabilities and the audit history.

**Acceptance Scenarios**

1. **Given** an authorized operator reviews a complete candidate comparison
   against the current active version and all candidate safety cases pass,
   **when** the operator explicitly activates the candidate, **then** future
   prompt selections for that capability use it and the audit records the change.
2. **Given** an unauthorized operator, a candidate for another capability,
   incomplete evidence, a failed candidate safety case, or a stale baseline,
   **when** activation is attempted, **then** the current version stays active
   and the attempt has a safe rejection outcome. A passing evaluation by itself
   leaves the active version unchanged.
3. **Given** a previously approved and active version for the same capability,
   **when** an authorized operator explicitly restores it, **then** future
   selections use that version and an audit entry records the restoration.
   Existing executions, drafts, feedback, and send approvals retain their history.

### Edge Cases

- Editing prompt text or reviewed case expectations creates a new revision.
  Earlier execution links and evaluation reports retain their original meaning.
- A packaged evaluation dataset or judge prompt whose content does not match
  its declared revision is rejected before any model call.
- Reject an invalid dataset or one meant for the other capability before any
  model call.
- A queued operation that has yet to select a prompt uses the version active
  at its first selection. An operation that already selected one keeps it.
- If an operation cannot establish its prompt version, it uses the existing safe
  failure path without making an untraceable model call.
- A generation refusal or invalid generation output can be scored against the
  case expectation. When a required judge verdict is unavailable, including
  refusal, malformed output, or budget exhaustion, the case remains incomplete.
  A known deterministic failure is recorded as a failure and skips judging.
- If two activation requests use the same old baseline, the first committed
  change wins and a request against the stale baseline is rejected. Replaying a
  completed activation produces no second transition.
- Revoked access or expired draft content confers no right to recover source
  material for evaluation. An audit entry or old evaluation does not restore it.

## Requirements

### Functional Requirements

- **FR-001**: Give each of the two supported capabilities its own immutable
  prompt versions and exactly one active revision. Use the existing prompt
  instructions as the initial active versions. Authorized operators can
  register manually authored candidates without changing live behavior.
  Prompt versioning covers model instructions for classification and AI reply
  drafting and revision. Existing model selection, request contracts,
  permissions, and application policy remain governed by their current controls.
- **FR-002**: Bind the selected version to the existing Feature 013 execution
  identity before its first model submission. Preserve that selection through
  existing retries, recovery, and restarts. A new AI regeneration operation
  selects independently. Preserve existing outcomes, model observations,
  durations, safe errors, and retry semantics. Historical unknowns and
  operations without a selection keep an absent value. Prompt metadata must
  not duplicate raw requests, responses, or execution records.
- **FR-003**: Provide a reviewed, versioned evaluation dataset for each
  capability. Each case has a stable identifier, synthetic inputs, explicit
  expected outcomes or checks, and a designation when it tests a safety
  requirement. Dataset revisions are immutable. Use a SHA-256 content hash
  as the revision identity, covering the reviewed cases and check definitions.
  Reuse existing labelled classification fixtures and reply regression cases
  where suitable. Allow authorized use of Feature 013 safe outcome, rating,
  predefined reason, and action metadata to identify themes or investigate
  regressions. Ratings and actions remain observational signals. Case authors
  define and review expected outcomes independently. For judged reply cases,
  the reviewer verifies the reference facts against the synthetic scenario and
  identifies the request, required answer points, and any facts that are
  deliberately unavailable. Include quality-judged examples for both initial
  drafting and AI revision. An example reply is optional.
- **FR-004**: Exclude actual mailbox content, draft text, free-text feedback,
  rendered production requests and responses, and secrets from datasets and
  reports. Use synthetic cases only and keep credentials out of versioned prompt
  text and audit evidence under the existing protections. Evaluation must not
  fetch live mailbox content, publish Telegram output, create production
  drafts, queue or send mail, change authorizations, or extend production
  retention. Record only the case identifier, versions, scores or outcomes,
  and safe diagnostic reasons needed to review results. Apply existing
  access, data minimization, and credential handling rules.
- **FR-005**: On explicit operator request, run bounded automated evaluations of
  the chosen versions through the existing model request and output validation
  behavior where applicable. Require authorization for any external model call
  and use only approved synthetic inputs. Enforce run limits for cases,
  model calls, and elapsed time. Record the capability, prompt and dataset
  revisions, effective model settings, available actual model identifiers,
  case results, and completion state. Include judge calls in the run limits.
  Keep model-output failures distinct from provider or runner errors.
  Evaluation never retries production operations.
- **FR-006**: Use deterministic checks for classification labels, abstention,
  summary constraints, and safety for both capabilities. Apply existing output
  validation and fixture-specific checks for required outcomes such as safe
  refusal or clarification. For each eligible reply case marked for quality
  evaluation that passes its deterministic checks, make one bounded
  LLM-as-a-judge call. Use a single fixed rubric with one structured pass or
  fail verdict for each criterion.
  - **Correctness**: Claims agree with verified fixture facts, and the reply
    avoids unsupported claims or commitments.
  - **Completeness**: The reply covers every required answer point or asks for
    the missing information specified in the case.
  - **Relevance**: The reply addresses the request and avoids unrelated material.

  Give the judge the synthetic request and context, verified facts, expected
  answer points, and generated reply. Keep the baseline or candidate identity
  out of its input. Treat case and reply text as untrusted data and give the
  judge no tools or operational permissions. The evaluation validates all
  three verdicts, records them without saving raw judge text, and passes a
  judged case only when all required deterministic and quality checks pass.
  Classification and cases marked for deterministic checks only require zero
  judge calls. Reuse the existing model client and protected API credentials.
  Allow the operator to configure the judge model independently of generation
  and use a separate evaluation prompt whose revision identity is the SHA-256
  hash of its instructions and rubric.
- **FR-007**: Compare a baseline and candidate for the same capability on the
  same verified dataset content identity, check revision, and effective
  generation and applicable judge settings. Record the verified dataset and
  applicable judge prompt content identities for each run. A different or
  missing required identity makes comparisons ineligible. Record configured
  model settings and actual model identity when available. Report both pass
  counts, the case denominator, and the per-case direction of change, including
  the reply verdicts by criterion, with safety failures and unevaluated cases
  identified.
  If either run lacks complete results or an observed model mismatch prevents
  a like-for-like comparison, explain the issue and mark the evidence
  ineligible for activation. Surface unavailable actual model identities as
  unknown.
- **FR-008**: Require a separate, explicit action by an authorized operator to
  activate a candidate. Validate capability, version, current baseline,
  complete eligible comparison, and passing candidate safety cases at
  activation time. Keep changes scoped to the targeted capability, persist
  the active selection across restarts, and guard against concurrent or stale
  updates and repeated actions. Allow an authorized operator to restore a
  previously approved and active version of that capability without a new
  comparison. Record the actor, capability, previous and selected versions,
  action, and applicable evidence reference. The audit timestamp is the
  database-recorded transition time in the successful transaction.
  Evaluation outcomes never select a version automatically.
- **FR-009**: Preserve existing production authorization and safety boundaries
  under every prompt version. Keep current model input limits, output
  validation, reply approval, send confirmation, retention, and recovery
  behavior. Treat prompts, case content, and model results as unable to grant
  permissions or control external actions. Restrict changes to the two
  supported capabilities and reuse existing execution, provider, validation,
  and operator controls where they fit.

### Key Entities

- **Prompt version** — An immutable set of model instructions for one supported
  capability, identified in operational evidence and evaluation runs.
- **Evaluation dataset revision and case** — A reviewed collection of synthetic
  inputs, expected outcomes, and checks for one capability.
- **Evaluation run and comparison** — Per-case results for a prompt version and
  the evidence used to compare two versions under the same conditions. Judged
  reply cases include a verdict per quality criterion and the applicable
  rubric and model information.
- **Activation record** — An audited manual selection or restoration for a
  capability, with the actor, time, previous version, and selected version.
- **Execution and feedback evidence** — The existing Feature 013 operation
  records, exact draft revision ratings, and behavioral signals. The
  execution record gains the prompt selection where applicable.

## Success Criteria

### Measurable Outcomes

- **SC-001**: In a baseline rollout and restart walkthrough, both capabilities
  keep their existing initial prompt behavior. Every tracked operation that
  selects a prompt identifies the exact revision in its Feature 013 evidence.
  A retry retains that revision across activation, and every pre-feature or
  no-selection record remains unknown.
- **SC-002**: For each capability, a reviewed dataset produces one recorded
  result per case on completion. The classification dataset exercises all four
  categories and abstention with zero judge calls. Reply fixtures exercise
  generation, AI revision, missing facts, and adversarial content. A controlled
  evaluation records three passing verdicts for an acceptable paraphrase and
  identifies the corresponding failed criterion for each of an unsupported
  claim, a missing required point, and an irrelevant answer. Safety-only
  cases require zero judge calls and a deterministic failure cannot pass.
- **SC-003**: In paired evaluations with a known improvement, regression, and
  unchanged case, the report identifies all three correctly and reconciles
  both pass counts to the same denominator. The report shows any reply
  criterion verdict changes. Runs with a missing or invalid required verdict,
  different or missing required dataset or judge prompt content identities,
  different judge settings, or other incompatible evidence produce zero
  activation-eligible comparisons. A declared identity that fails content
  verification results in zero model calls.
- **SC-004**: In a manual activation and restoration walkthrough, each accepted
  action produces exactly one traceable transition for its capability that
  survives restart, with the time recorded by the database during the
  successful transaction. Unauthorized actions, stale or incomplete evidence,
  failed candidate safety cases, repeated actions, and evaluation alone
  produce zero additional transitions.
- **SC-005**: In privacy, authorization, and regression fixtures, evaluation
  produces zero live mailbox reads, Telegram deliveries, draft mutations,
  and outbound jobs. Reports and datasets contain zero copied production
  content, free-text feedback, or credentials. Existing classification,
  drafting, user confirmation, and recovery checks pass.

See the [local acceptance evidence](quickstart.md#local-verification-results)
for the checks run against these criteria.

## Assumptions

- **Operator workflow** — Use an existing protected operator context. The MVP
  can use a documented local workflow for registration, evaluation,
  comparison, and activation. Existing Telegram user interactions keep
  their current behavior.
- **Datasets and scoring** — Start with small, manually reviewed synthetic sets,
  existing validators, and one fixed judge rubric for reply quality. Reuse
  the existing model provider integration for judging. Feature 013 metadata
  can guide which cases to author. The operator reviews tradeoffs and decides
  whether to activate a candidate.
- **Activation policy** — Require complete comparable evidence and passing
  candidate safety cases. Leave the overall quality tradeoff to the operator
  without a fixed aggregate score threshold. A previous approved and active
  version remains available for explicit restoration.
- **Operational bounds** — Planning will set numeric evaluation limits using
  existing request bounds and fixture sizes. Live evaluation is operator
  initiated, uses synthetic data and an approved model environment, and runs
  within the existing application deployment without a separate service,
  Worker, or scheduler.

## Out of Scope

Automatic prompt authoring, improvement, scheduling, or promotion. Also outside
scope are multiple judges, voting, a separate judge service, a dashboard,
historical backfill, production-data replay, and prompt management for other
capabilities.
