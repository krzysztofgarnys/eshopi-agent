# Feature Specification: Prompt Improvement Agent

**Feature Branch**: `015-prompt-improvement-agent`

**Created**: 2026-12-25

**Status**: Approved for implementation, including the feedback coverage clarification.

**Input**: On demand, use negative feedback and evaluation failures to propose
and evaluate an improved prompt. Recommend whether to adopt it and require
explicit human approval before activation.

## Clarifications

### Session 2026-12-25

- **What if the baseline already passes every existing case?** Return a
  no-improvement recommendation when the paired comparison shows no measurable
  gain. End the improvement run with the baseline active and the candidate
  inactive.
- **How can feedback reveal a weakness the suite misses?** Add a human-reviewed
  synthetic case in a new dataset revision that retains the existing cases
  and checks. Run both prompt versions on that revision.
- **What must the regression test demonstrate?** The baseline fails the
  added case and the candidate corrects it, with safety checks passing and
  explicit human approval still required for activation.
- **How is a feedback theme covered?** The selected dataset revision must
  contain an explicit, human-reviewed association from its predefined feedback
  reason code to a synthetic case in that revision. Report observed themes
  without an association as uncovered.

## User Scenarios & Testing

### User Story 1 - Propose and evaluate one prompt change (Priority: P1)

As the deployment owner, I want to test a proposed change to the active prompt
so I can decide whether it addresses observed problems without introducing
regressions.

**Why this priority**: A paired evaluation gives the reviewer evidence for
deciding whether the proposed change is worth adopting.

**Independent Test**: For each supported capability, provide eligible evidence
and controlled model responses. Request improvement and inspect the candidate,
the paired comparison, and the active version.

**Acceptance Scenarios**

1. **Given** a selected capability and eligible negative ratings, evaluation
   failures, or both, **when** the owner requests improvement, **then** the
   analysis identifies the observed issues and evidence gaps. It associates
   ratings with the exact source revision and active prompt where that link is
   known. Either evidence source can support a proposal on its own.
2. **Given** usable evidence and an authorized model request, **when** the
   model returns valid, changed instructions, **then** one immutable, inactive
   candidate is registered for the selected capability. Its comparison uses
   fresh baseline and candidate runs on the same reviewed synthetic dataset
   revision, with matching checks and applicable model and judge settings.
3. **Given** a complete, comparable result, **when** the owner reviews it,
   **then** the recommendation identifies the baseline and candidate, reports
   pass counts and case-level changes, and explains how the measured changes
   relate to the proposal. A measurable gain with passing candidate safety
   checks and zero case or criterion regressions yields a recommendation to
   consider activation. When there is no measurable gain, including when both
   versions pass every case and applicable criterion, the outcome is
   **No improvement demonstrated** and the candidate stays inactive.
   A regression or safety failure is reported as a reason to keep the current
   version even when some cases improve.
4. **Given** no eligible problem evidence, **when** improvement is requested,
   **then** the owner receives an insufficient-evidence outcome and no candidate
   is generated. **Given** the model refuses or returns invalid, unsafe, or
   unchanged instructions, **when** generation ends, **then** the owner receives
   a safe reason and no candidate is registered.
5. **Given** eligible feedback points to a weakness the current suite misses,
   **when** an authorized reviewer adds a synthetic case with independently
   reviewed expectations, **then** the extended dataset has a new revision
   that retains the existing cases and checks. Both prompt versions are
   evaluated against that revision. If the baseline fails the new case and
   the candidate passes it with all safety checks passing and no regressions,
   the recommendation cites the corrected case and leaves the baseline active
   pending explicit approval.
6. **Given** eligible feedback identifies a predefined theme with no reviewed
   association in the selected dataset revision, **when** both prompt versions
   pass every case, **then** the result lists that theme as uncovered and
   reports **No improvement demonstrated** without activation.

### User Story 2 - Review and explicitly decide whether to activate (Priority: P1)

As the deployment owner, I want to control when a tested candidate takes effect
so reviewing a recommendation leaves live behavior under my authority.

**Why this priority**: Active prompts govern future production behavior.

**Independent Test**: Start with a registered candidate and controlled
evaluation reports. Exercise review, explicit activation, and denied or stale
activation attempts.

**Acceptance Scenarios**

1. **Given** a favorable recommendation and no explicit approval, **when**
   improvement completes or the report is reviewed, **then** the same prompt
   remains active. **Given** the owner later explicitly activates the identified
   candidate through Feature 014, **when** its existing checks pass, **then**
   the approved version is selected and the existing audit records the change.
2. **Given** incomplete or incompatible evaluation results or a baseline
   activation superseded during the run, **when** the result is reported,
   **then** the owner sees why it is inconclusive and receives no favorable
   recommendation. An already registered candidate remains inactive and its
   identifier is available for investigation.
3. **Given** an unauthorized requester, a failed candidate safety case, a
   stale baseline, or missing eligible comparison evidence, **when**
   activation is attempted, **then** Feature 014 rejects it and the active
   version stays the same.

### User Story 3 - Keep improvement within existing evidence and permissions (Priority: P1)

As a mailbox owner, I want the improvement workflow to respect existing
privacy and authorization controls so it cannot disclose private material or
act on my mailbox.

**Why this priority**: Improvement combines operational evidence with external
model calls and creates reusable prompt instructions.

**Independent Test**: Request a run with scoped evidence mixed with unrelated,
expired, or revoked material, then repeat from unauthorized operator contexts
and with an unapproved provider configuration.

**Acceptance Scenarios**

1. **Given** a requester without the existing operator authority, **when**
   improvement is requested, **then** the request is denied before evidence is
   disclosed, a model is called, or a candidate is registered. An authorized
   request without permission for model processing also makes zero model calls.
2. **Given** eligible metadata alongside source emails, drafts, feedback
   comments, secrets, and records outside the permitted scope, **when** an
   authorized run completes, **then** only permitted metadata informs the
   proposal. Excluded material is absent from model inputs, versioned prompts,
   recommendations, and audit records. Source access and expiry rules still
   apply throughout the run.
3. **Given** evidence or model output attempting to direct an external action
   or change a permission, **when** improvement processes it, **then** there
   are no live mailbox reads, draft mutations, Telegram deliveries, queued or
   sent messages, permission changes, or prompt activations.

### Edge Cases

- A negative rating with no predefined reason counts as a negative signal
  with an unknown cause. Classification has no direct rating workflow in
  Feature 013. Unattributed feedback and other versions' evidence cannot be
  credited to the active prompt.
- Provider errors, incomplete runs, and unavailable judge verdicts are
  evidence gaps. They do not establish prompt quality failures.
- Passing the existing suite establishes performance on its reviewed cases.
  An eligible feedback theme outside that coverage can still justify a
  proposal or guide review of a new synthetic case.
- A timeout, exhausted run limit, interrupted request, or storage failure
  yields a safe incomplete or failed outcome. Any committed candidate stays
  inactive. The workflow never retries a production operation.
- An activation followed by restoration to the same prompt version still
  supersedes the captured baseline activation.

## Requirements

### Functional Requirements

- **FR-001**: Run only on an explicit request in Feature 014's protected
  operator context for one selected capability: email classification or AI
  reply generation, including AI revision. Verify operator authority before
  reading evidence or changing records. Verify the applicable authorization
  for evidence use and external model processing before each use. Run within
  the existing application deployment without a separate service or scheduler.
- **FR-002**: Capture the active prompt version and its activation as the
  baseline. Analyze the available, authorized Feature 013 negative ratings and
  predefined reasons reliably linked to the exact result revision and baseline
  prompt. Analyze scored Feature 014 case and criterion failures for that
  baseline under compatible evaluation conditions. Identify evidence sources,
  failure themes, and gaps. Preserve the distinction between observed feedback
  and independently checked failures. Stop with insufficient evidence when
  neither source provides an eligible negative signal.
- **FR-003**: Limit analysis and model input to the baseline instructions,
  permitted evidence projections such as counts, predefined reason codes,
  synthetic case identifiers and failed check categories, and reviewed
  synthetic material as allowed by Feature 014. Exclude source email content,
  summaries, draft text, free-text feedback, production model requests and
  responses, and credentials from the improvement workflow. Respect scope,
  revocation, and expiry. Keep safe references under the applicable audit
  rules without copying source evidence or extending its retention.
- **FR-004**: Use the existing LLM client to generate at most one candidate
  for the request. Treat evidence and generated output as untrusted. Keep
  model calls bounded and give the model no tools or operational permissions.
  Validate the proposed instructions under existing prompt protections and
  the selected capability's instruction scope before registration. Register
  only valid, changed instructions as one immutable, inactive version using
  Feature 014. On generation or registration failure, surface a safe outcome
  and stop before evaluating a candidate.
- **FR-005**: Run the baseline and candidate through Feature 014's bounded
  evaluations on the same verified, reviewed synthetic dataset revision with
  matching checks and effective generation and applicable judge settings.
  Reuse Feature 014's comparability, completeness, and safety checks. Keep
  those checks and expected outcomes outside the model's authority to change.
  Allow authorized reviewers to extend a dataset with synthetic cases based
  on known weaknesses identified from permitted feedback metadata. Require
  human review of the synthetic inputs and independent review of expected
  outcomes under Feature 014 before use. Publish the extension as a new
  immutable revision that retains the existing cases and checks. Run both
  versions anew on the full extended revision when testing the added cases.
  Require an explicit, human-reviewed association between a predefined
  feedback reason code and a synthetic case in that revision before treating
  the theme as covered. Keep the association with the reviewed revision.
- **FR-006**: Report the capability, captured baseline and candidate version,
  verified dataset revision for each run, evaluation references, evidence
  themes and gaps, and a justified recommendation based on the paired results.
  Show the common case denominator, pass counts, and changes at case and
  applicable criterion level. Identify safety failures and unavailable
  results. Recommend considering activation only with a current baseline,
  complete comparable results, all candidate safety checks passing, at least
  one case or applicable criterion changing from fail to pass, and zero
  pass-to-fail changes at either level. For a complete comparable result with
  no case or criterion changing from fail to pass, report
  **No improvement demonstrated** and finish with the baseline active and
  the candidate inactive. This applies when the
  baseline already passes every case and criterion in the selected revision.
  Identify any regression or safety failure as a reason to keep the baseline,
  including when other results improve. Report incomplete, incompatible, or
  stale results as inconclusive.
  List observed, authorized feedback themes without a reviewed association
  in the selected verified dataset revision as uncovered. Preserve ratings
  with no predefined reason as an unknown-cause evidence gap.
- **FR-007**: Require a separate, explicit human activation of the exact
  candidate by an authorized operator using Feature 014. At activation,
  enforce the existing capability, current baseline, comparison eligibility,
  and safety checks. The improvement workflow and its recommendation confer
  no activation authority and make no changes to approval or restoration
  policy.
- **FR-008**: Trace the initiating actor, time, capability, operation and safe
  outcome under one request identifier with version and evaluation references
  when available. Preserve existing production authorization, output
  validation, reply approval, send confirmation, retention, and recovery
  rules. Improvement must produce zero production actions.

### Key Entities

- **Improvement request** — An authorized, on-demand run for one capability,
  with a trace identifier and the baseline version and activation it captured.
- **Evidence summary** — Permitted feedback and scored failure signals,
  attribution, and evidence gaps.
- **Candidate and paired evaluations** — Existing immutable prompt and
  evaluation records linking the proposed instructions to reviewed outcomes
  on a single dataset revision.
- **Recommendation** — A review outcome linked to the compared revisions and
  results, with the justification and any evidence gaps.

## Success Criteria

### Measurable Outcomes

- **SC-001**: For each capability, a controlled request with eligible evidence
  registers exactly one inactive candidate and produces one baseline and one
  candidate result against the same reviewed cases. Requests with no eligible
  evidence result in zero candidates and zero model calls. Refused, invalid,
  unsafe, and unchanged proposals result in zero registered candidates.
- **SC-002**: In a comparison exercise covering a gain, a tie, a regression
  masked by higher aggregate scores, a failed safety case, incomplete and
  mismatched evidence, and a stale baseline, only the complete, comparable,
  safe, regression-free gain receives a favorable recommendation. When both
  versions pass every case and applicable criterion, the report returns
  **No improvement demonstrated** and produces zero activation transitions.
  Comparing an original-revision run with an extended-revision run returns
  an inconclusive result.
  An automated regression test verifies that an observed theme without a
  reviewed association is reported as uncovered even when both versions
  pass every case in the selected revision.
  Each recommendation explains its outcome using the corresponding evidence.
- **SC-003**: Finalizing or reading recommendations produces zero active
  version transitions. One eligible explicit activation produces one audited
  transition for the chosen capability. Unauthorized or ineligible attempts
  produce zero transitions.
- **SC-004**: Authorization, privacy, and interruption exercises show zero
  unapproved model calls, zero excluded content in improvement artifacts or
  model submissions, and zero live production actions. Every exercised
  request has a traceable safe outcome, and expired content follows its existing
  lifecycle.
- **SC-005**: An automated regression test first verifies that the baseline
  passes all cases and applicable criteria on the original reviewed synthetic
  revision. The test then adds a reviewed synthetic case for a weakness
  identified from permitted feedback, records the reviewed theme association,
  and runs both versions on the same extended revision. The baseline still
  passes the original cases and fails the added case. The candidate passes
  the added case without regressions or
  safety failures. The report cites the corrected case and recommends
  considering activation. The run produces zero activation transitions before
  explicit human approval.

## Assumptions

- Use the deployment owner's existing protected local operator workflow.
  Feature 013's Telegram feedback remains the source of production ratings.
- Restrict the MVP to the two versioned email capabilities and one proposal
  per request. Reuse Feature 014's dataset review and revision process for
  manually authored extensions and reuse the existing judge rubric. There is
  no automatic case authoring, production replay, or scheduled improvement.
- The conservative recommendation rule in FR-006 is proposed for review.
  Feature 014 continues to govern activation eligibility and the human
  decision. A synthetic gain does not establish a production improvement.
- Planning will set numeric evidence and generation limits using the existing
  model and evaluation bounds. Feature 013 supplies safe feedback evidence
  and Feature 014 supplies version attribution and operator controls.
  See [Feature 013 evidence](../013-execution-evaluation-feedback/data-model.md)
  and the [Feature 014 operator contract](../014-prompt-versioning-ai-evals/contracts/prompt-ops.md).
