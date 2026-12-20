# Feature Specification: Automatic Error Recovery and Retry

**Feature Branch**: `012-automatic-error-recovery`

**Created**: 2026-12-19

**Status**: Approved with the proposed MVP defaults

**Input**: Automatically recover authorized recurring email monitoring and AI classification after transient failures.

## User Scenarios & Testing

### User Story 1 - Inbox monitoring recovers on its own (Priority: P1)

As the operator, I want an authorized monitor to recover from an IMAP outage so I can receive new-mail notices without resuming the task myself.

**Independent Test**: Simulate an outage on one of two authorized mailboxes, restart the Worker during a retry delay, then restore access.

1. **Given** a monitor with a recorded cursor, **when** a retryable IMAP failure occurs, **then** the monitor keeps its cursor and schedules one eligible retry.
2. **Given** a retry scheduled in the future, **when** the Worker restarts, **then** the due time and counter survive, and the retry is eligible only when due.
3. **Given** an outage that exceeds the initial retries, **when** failures continue, **then** the monitor checks at the capped recovery interval while the other mailbox remains eligible on its own schedule.
4. **Given** that IMAP access returns, **when** the next eligible check succeeds, **then** the monitor continues from the preserved cursor, delivers each new-mail notice at most once, and returns to its configured cadence without replaying missed schedule slots.

### User Story 2 - Classification recovers independently (Priority: P1)

As the operator, I want safe retries of authorized email classification while continuing to receive mailbox counts during a classifier outage.

**Independent Test**: Repeatedly return a known transient classifier rejection, record a separate uncertain submission, then restore the classifier.

1. **Given** an active classification grant, **when** eligible work fails with a known transient rejection, **then** the classification retry is deferred under the recovery policy and read-only mailbox monitoring can continue under its own grant.
2. **Given** an uncertain submission, **when** the Worker restarts or the classifier recovers, **then** that submission is never automatically replayed and its existing safe outcome remains visible.
3. **Given** work that is still eligible under the same authorization and mailbox namespace, **when** a retry succeeds, **then** classification returns to its normal scheduling and produces at most one terminal classification per item. A previously delivered count notice is never repeated.

### User Story 3 - The operator sees useful updates and retains control (Priority: P1)

As the operator, I want a single notice about a sustained failure and a recovery notice when service returns. My pauses and revocations must always take precedence.

**Independent Test**: Let an outage cross the notice threshold, restart during the outage, and test recovery, manual pause, and revocation as separate cases.

1. **Given** a sustained outage, **when** the notice threshold is reached, **then** the authorized Telegram chat receives one safe ongoing-failure notice. Later retries and restarts do not create duplicates.
2. **Given** an outage for which an ongoing-failure notice was delivered, **when** the affected operation succeeds again, **then** the chat receives one recovery notice. A brief outage below the threshold produces neither notice.
3. **Given** a retry is waiting, **when** the operator pauses or deletes the task, revokes authorization, or replaces the authorized account binding, **then** the pending retry and unsent recovery notices are invalidated. An attempt that already started cannot publish effects after its authorization becomes invalid.
4. **Given** a permanent authentication, authorization, configuration or protocol failure, **when** it is recorded, **then** the affected operation stops automatic retries and reports a safe reason requiring operator action.

### Edge Cases

- A classifier request times out after submission or Telegram delivery has an unknown outcome. Apply existing uncertainty safeguards and exclude that attempt from automatic replay.
- The mailbox namespace changes during recovery. Apply existing cursor invalidation and reauthorization rules. Work from the old namespace is ineligible.
- The Worker loses a claim or multiple Workers see the same due retry. Only a valid claimant may advance recovery state or publish an outcome.
- A long outage crosses multiple interval or calendar slots. Recover once, then use the next future slot under the original schedule and timezone.
- An outage becomes permanent or the operator ends its scope before recovery. End the episode without reporting a successful recovery.
- Recovery occurs while the ongoing-failure notice is still queued. Suppress stale notices that have never been dispatched. A recovery notice requires confirmed delivery of the ongoing-failure notice.
- All pending classification work expires during an outage. Discard expired work and assess recovery on the next eligible classification. An empty queue does not prove service recovery.
- A legacy monitor is held or has no scheduled next run at deployment. Deployment must preserve that state and its existing operator-controlled recovery path.

## Requirements

### Functional Requirements

- **FR-001**: Classify eligible failures as known transient, permanent, or uncertain using safe codes. Known transient failures include temporary IMAP connection failures and verified retryable classification rejections. Permanent failures include invalid configuration, credentials, authorization, and incompatible protocol responses. A generic or ambiguous failure alone is insufficient to schedule a retry.
- **FR-002**: Automatically retry known transient failures for recurring IMAP monitoring and separately authorized email classification. Keep each recovery episode scoped to its task, authorized mailbox and operation. An affected mailbox must not block other mailboxes. Classification recovery must allow count-only monitoring to continue where the monitoring grant permits it.
- **FR-003**: Apply one reusable retry policy with exponential backoff and jitter, followed by bounded periodic attempts during a prolonged outage. The policy must prevent early attempts and catch-up bursts after downtime. Respect an applicable provider-directed minimum retry time.
- **FR-004**: Persist retry scheduling and state in PostgreSQL. Record safe reason codes, consecutive failure and retry counts, first and last failure times, the next eligible attempt and the recovery time. Claim and settle retries safely under concurrent execution and reuse existing audit and retention boundaries.
- **FR-005**: On successful recovery, close the episode, clear its retry schedule, and resume the applicable operation on its next future normal schedule. Preserve committed IMAP cursor progress, existing namespace handling and existing protections against duplicate counts and classification outcomes.
- **FR-006**: Require a currently active task and the applicable account and grants before a retry and before publication. Invalidate retry eligibility after pause, deletion, revocation or replacement of the bound authorization. Existing manual resume and reauthorization rules apply to the next eligible schedule. Never grant permissions or re-enable a held task automatically.
- **FR-007**: Use the existing Telegram delivery safeguards to issue a safe ongoing-failure notice and, after confirmed recovery, a recovery notice to the authorized chat. Deduplicate by episode and notice type across repeated failures, concurrent execution and restarts. Apply existing uncertain-delivery handling, and exclude credentials, message content and raw provider details.
- **FR-008**: Preserve SMTP confirmation, delivery and uncertain-outcome handling, existing authorization and duplicate-notification safeguards, and email reply generation. Apply the new policy only to recurring IMAP and classification work.
- **FR-009**: Include automated coverage for failure classification, timing, recovery and safeguards, PostgreSQL coverage for persistence, restart, concurrency and authorization invalidation, and a minimal E2E smoke procedure using the existing isolated E2E setup.

### Key Entities

- **Recovery episode** captures the authorized task and operation, retry eligibility, safe reason, counts, failure timestamps and successful recovery timestamp.
- **Recovery notice** is a scope-bound, deduplicated report that an episode is ongoing or recovered.

## Success Criteria

- **SC-001**: An outage spanning at least three eligible attempts and one Worker restart recovers on a subsequent eligible attempt without manual resumption. The configured cadence returns without a missed-slot burst.
- **SC-002**: In a two-mailbox test, the unaffected mailbox continues its checks during an outage on the other mailbox. Separately, a classification outage does not block authorized count-only monitoring.
- **SC-003**: Each sustained episode produces at most one ongoing-failure notice and at most one recovery notice. A brief unreported episode produces zero recovery notices. Restart and competing Workers add zero duplicates.
- **SC-004**: The authorization and non-replay test matrix produces zero external retries after a pause, revocation or permanent failure, zero replays of uncertain submissions or deliveries, and zero duplicate new-mail notices during recovery.

## Assumptions

- **Proposed retry defaults.** Start at 30 seconds, double the nominal delay after consecutive failures, and vary a delay by up to 20% without exceeding the 15-minute policy cap. At the cap, continue periodic attempts while the task stays eligible. A longer explicit provider minimum takes precedence. Timing uses built-in defaults with no new operator flags.
- **Proposed notice defaults.** Send one ongoing notice after the third consecutive transient failure of an episode. Send a recovery notice only if the ongoing notice was delivered. Skip periodic reminders during the same episode in the MVP.
- **Proposed work boundary.** Retry only classification work that is still eligible under its original authorization, source and retention rules. Keep mailbox counts independent and never replay uncertain classifications. Existing Telegram delivery, scheduler and Worker infrastructure remain the basis for this feature.
- Existing held tasks are excluded from automatic enrollment. Restarts and migrations preserve intentional and legacy holds for operator review.

## Out of Scope

- Changes to SMTP retry semantics, automated reply regeneration recovery, and advanced circuit breaker infrastructure.
- Prompt improvement, AI evaluations, new external integrations and comprehensive operational dashboards.
