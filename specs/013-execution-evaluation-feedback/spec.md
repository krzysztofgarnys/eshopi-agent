# Feature Specification: Execution Evaluation & Feedback

**Feature Branch**: `013-execution-evaluation-feedback` (proposed)

**Created**: 2026-12-20

**Status**: Specification and defaults approved

**Input**: Measure email classification and AI reply generation outcomes and collect
feedback on exact Telegram draft results and revisions.

## User Scenarios & Testing

### User Story 1 - Measure email execution outcomes (Priority: P1)

As an operator, I want evidence of what the agent ran and how it ended so I can
distinguish execution failures from poor draft quality.

**Why this priority**: Reliable execution evidence is useful even when the user
leaves no feedback.

**Independent Test**: Exercise both operations with successful, failed, and
uncertain outcomes, plus a classification retry. Inspect their saved evidence.

**Acceptance Scenarios**:

1. **Given** a new email classification or AI reply-generation operation, **when**
   it settles, **then** its original execution is traceable to one recorded outcome,
   including the model used, measured duration, safe error reason, and retry details
   wherever those facts are available and applicable.
2. **Given** a classification is delayed by backoff or an attempt has an uncertain
   provider outcome, **when** its evidence is inspected, **then** the existing
   retry and uncertainty states remain distinguishable from success. Evaluation
   neither changes retry eligibility nor resubmits the request.
3. **Given** an older execution with incomplete evidence, **when** it is inspected,
   **then** only recorded or reliably derivable values are available. Missing
   values remain unknown.

### User Story 2 - Rate an exact draft result in Telegram (Priority: P1)

As the authorized user, I want to rate the draft I actually saw and optionally
explain a negative rating so the evidence reflects that specific version.

**Why this priority**: Direct ratings provide a quality signal independent of
whether I revise, discard, or send a draft.

**Independent Test**: Rate an eligible result positively and a different result
negatively. Exercise the predefined reason and free-text paths on separate
results, then retry submissions and try an older revision or foreign chat.

**Acceptance Scenarios**:

1. **Given** a current eligible draft result in my authorized private chat,
   **when** I select positive feedback, **then** I receive acknowledgement and
   the rating is saved against the exact result and revision.
2. **Given** an eligible draft result, **when** I choose negative feedback,
   **then** I can use a predefined reason, optionally submit my own comment as
   an alternative, or finish without detail. The rating can be completed without
   supplying text.
3. **Given** feedback has been recorded, **when** the same result is displayed
   again or a submission is repeated, including after a restart, **then** it
   yields one rating for that result and revision.
4. **Given** a control or comment prompt is foreign, superseded, expired, or
   revoked, **when** it is used, **then** it saves no feedback and discloses no
   draft or mailbox details.

### User Story 3 - Capture what the user did with a draft (Priority: P2)

As an operator, I want to distinguish a revision request, discard, and confirmed
send so I can see what the user did independently of what they rated.

**Why this priority**: Actions add evidence from the existing workflow even when
the user skips an explicit rating.

**Independent Test**: Request a revision, discard a draft, and open and confirm a
send preview on eligible drafts. Repeat actions and inspect the saved signals.

**Acceptance Scenarios**:

1. **Given** a draft result, **when** a Revise request is accepted, **then** the
   signal refers to the source result and revision shown before the request.
   A later generation outcome is recorded separately as execution evidence.
2. **Given** the existing Discard flow completes successfully, **when** its
   result is inspected, **then** there is one discard signal for the discarded
   revision.
3. **Given** an eligible send preview, **when** the existing confirmation
   successfully queues the exact reviewed revision, **then** there is one
   confirmed-send signal. Opening a preview or replaying confirmation produces
   zero additional signals. Delivery status remains a separate outcome.

### Edge Cases

- A new draft revision supersedes a result while the user is entering a comment.
  The old prompt becomes ineligible and its input is never attached to the new revision.
- Concurrent taps or a repeated comment submission yield at most one explicit
  rating. A failed save can be retried against the same still-eligible result.
- A draft is discarded, queued, or expires after a rating is saved. Its existing
  lifecycle continues, and any retained safe evidence still refers to the original
  result and revision.
- The model changes after a run, a worker is interrupted, or a request settles
  before any model call. Unknown values remain unknown, with no substitution
  from the current configuration.
- An empty or unsafe comment creates no stored comment. The user can complete
  negative feedback without text.

## Requirements

### Functional Requirements

- **FR-001**: Record execution outcome evidence for email classification and AI
  reply generation, including AI revision or regeneration where it runs through
  the existing reply-generation workflow. Reuse the original execution identity
  and recorded facts. Retries and repeated processing must not create duplicate
  evidence for the same operation or known attempt.
- **FR-002**: Capture the operation status and available measured duration, model
  actually used, safe error reason, and retry information. Duration reflects
  measured processing, excluding known queue and retry wait. Keep missing or
  inapplicable values distinct from zero or success. Preserve the existing
  operation, authorization, retry, and uncertainty semantics.
- **FR-003**: Present positive and negative feedback controls on eligible
  Telegram email draft results in the authorized private chat. Negative feedback
  supports a predefined reason or an optional free-text comment. Show a safe
  acknowledgement when a rating is accepted. Feedback submission does not modify
  a draft or trigger generation or delivery.
- **FR-004**: Persist feedback in the existing PostgreSQL database. Associate a
  rating with the authorized actor and the exact underlying result and draft
  revision. Accept at most one explicit rating per actor for that result and
  revision, including through redisplay, replay, concurrency, and restart.
- **FR-005**: Capture accepted Revise, completed Discard, and successfully
  confirmed Send as distinct behavioral signals tied to the exact acted-on result
  and revision and the originating action. Record each accepted action once.
  A preview, denied or abandoned action, or retry of the same action adds no
  signal. A behavioral signal does not count as a positive or negative rating.
- **FR-006**: Apply the existing actor, private chat, bot, and applicable mailbox
  and draft authorization checks when a feedback control or comment is submitted.
  Reject stale or foreign targets, expired prompts, and revoked permissions.
  Preserve existing discard and send confirmations and all delivery safeguards.
- **FR-007**: Retain only the evidence needed for these outcomes and signals.
  Existing raw emails, draft text, model requests and responses, confirmation
  secrets, and credentials must never be copied into evaluation or feedback.
  Treat comments as untrusted text, show a length limit and guidance against
  pasting email content or credentials, and reject detected sensitive content
  without storing or echoing it. Feedback must not extend underlying content
  retention or authorize further reads.
- **FR-008**: Verify successful and failed operations, retry and restart,
  authorized ratings, revision binding, duplicate and unauthorized submissions,
  and the unchanged draft and send authorization flows.

### Key Entities

- **Execution evidence** — The existing classification or reply execution
  identity, outcome, and available safe model, timing, error, and retry facts.
- **Draft result and revision** — The existing authorized draft result and exact
  version the user saw or acted on. Redisplaying it leaves its identity intact.
- **Explicit feedback** — An actor's rating on a specific result and revision,
  time of acceptance, and any eligible negative reason or comment.
- **Behavioral signal** — An accepted Revise, completed Discard, or confirmed
  Send linked to its originating action and the result and revision it targeted.

## Success Criteria

### Measurable Outcomes

- **SC-001**: For classification and reply-generation fixtures covering success,
  known failure and uncertainty, every settled operation has one traceable
  outcome. Available timing and model evidence matches the fixture, and unavailable
  values remain unknown. A classification retry remains linked to its original
  operation without duplicating its outcome.
- **SC-002**: An authorized user can complete a positive rating and each negative
  feedback path from the draft result without copying identifiers. Repeated taps,
  redisplay, and replay after restart produce exactly one rating for each tested
  underlying result and revision.
- **SC-003**: In a revision, discard, and send walkthrough, each accepted action
  produces exactly one correctly linked signal. The unconfirmed send produces
  zero jobs and zero confirmed-send signals. The confirmed send queues the
  reviewed revision once.
- **SC-004**: All tested foreign, stale, expired, and revoked submissions save
  zero feedback. In fixtures containing recognizable credentials or raw message
  content, evidence contains zero copied source messages, credentials, or rejected
  comment text.

## Assumptions

- **Proposed rating defaults** — Keep the first accepted rating for each result
  and revision. Redisplay shares that rating. A subsequent eligible revision
  can be rated independently. Proposed negative reasons are factual issue,
  missing context, and tone or wording. The comment path covers other reasons.
- **Proposed retention default** — Apply the existing audit retention boundary
  to safe identifiers, outcomes, reason selections, and action types. Apply the
  existing draft-content retention boundary to optional comment text so that
  comments do not outlive the content they reference.
- **Existing workflow dependencies** — Build on email classification, AI reply
  generation, conversational result delivery, and automatic error recovery.
  Existing authorized accounts, draft revisions, and confirmations establish
  scope. There is no historical backfill or new operator-facing reporting view.

## Out of Scope

Prompt versioning, LLM-based semantic evaluation, AI Evals, automatic prompt
improvement, additional services, and dashboards.
