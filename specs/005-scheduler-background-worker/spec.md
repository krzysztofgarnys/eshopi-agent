# Feature Specification: Scheduler and Background Worker

**Feature Branch**: `005-scheduler-background-worker`
**Created**: 2026-12-15
**Status**: Implemented. Automated QA and the operator-confirmed smoke checks passed. Remaining manual checks and human review are pending.
**Input**: Run recurring tasks independently of Telegram polling and deliver authorized
scheduled reminders in Telegram.

See the [validation and evidence record](quickstart.md#verification-record) for acceptance
coverage and the pending live smoke test.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Receive an authorized reminder on schedule (Priority: P1)

As the authorized user, I can enable scheduled delivery for a reminder and receive it in my
authorized private Telegram chat while the polling process is stopped.

**Independent Test**: Confirm one reminder of each supported schedule type. Stop polling,
advance a controlled clock, and observe delivery and the saved next occurrence.

**Acceptance Scenarios**:

1. Given an authorized interval reminder, when the first elapsed interval ends, then the
   worker sends the stored text once and advances the next due time according to the original
   interval cadence.
2. Given authorized daily and weekly reminders, when their configured local times occur in
   their saved time zones, then the worker sends the reminders and records the applicable
   next due times. The worker can do this with polling stopped and no model access.
3. Given a reminder saved before background delivery was introduced, when the worker first
   sees it, then it sends nothing until the user expressly confirms scheduled delivery.

### User Story 2 - Keep control of scheduled delivery (Priority: P1)

As the authorized user, I can pause, resume, or delete a reminder and control whether future
messages can be sent.

**Independent Test**: Pause or delete a due reminder before dispatch, change the permitted
bot or recipient, and confirm a resume with the original authorized scope restored.

**Acceptance Scenarios**:

1. Given an occurrence that has been selected but has yet to be dispatched, when pause,
   deletion, or revocation takes effect before the final dispatch authorization check, then
   the worker sends nothing. A send already handed to Telegram cannot be recalled.
2. Given a paused, held, or legacy reminder, when the user confirms a preview explicitly
   authorizing scheduled delivery, then scheduling resumes from that confirmation under the
   previewed scope. Review items from earlier occurrences are never resent by resume.
3. Given a missing grant or a mismatch between the current permissions and the authorized
   actor, bot, or private destination, when the worker considers dispatch, then delivery is
   blocked and the reason is recorded for operator review. The worker does not substitute a
   different destination.

### User Story 3 - Recover without duplicating reminders (Priority: P1)

As the operator, I can restart the worker, inspect recorded outcomes, and distinguish retries
from failures or deliveries that need review.

**Independent Test**: Run two workers against the same due occurrence. Inject a definite
temporary rejection, a crash before dispatch, and a crash or timeout with an uncertain send.

**Acceptance Scenarios**:

1. Given two workers competing for the same occurrence, when both observe it as due, then only
   one can dispatch it. Restarting after confirmed delivery does not cause a second send.
2. Given a provably undelivered temporary rejection, when the retry becomes due, then the
   worker retries under the same occurrence identity within the retry policy. A permanent
   failure or exhausted retry budget is recorded without further attempts for that occurrence.
3. Given an interrupted send whose delivery cannot be verified, when processing recovers,
   then the worker records that outcome as requiring review, makes no automatic resend, and
   holds further sends for that reminder until the authorized user confirms resume.
4. Given downtime spanning several due times, when service recovers, then the worker applies
   the missed-occurrence policy, records skipped work, and persists the next future due time.

### Edge Cases

- An interval uses elapsed time. Daily and weekly schedules use the saved local time and time
  zone. A nonexistent local time is skipped. A repeated local time uses its earlier instant
  once. A restart does not reset an authorized interval's cadence.
- Graceful shutdown stops accepting new work. The worker records outcomes it can verify within
  its shutdown window. On restart, it can recover work that provably never dispatched, subject
  to the applicable deadlines. A send that may have left the process follows the uncertainty
  policy.
- A pause or delete cancels outstanding sends and retries that have yet to pass the final
  dispatch authorization check. Deleting the definition preserves earlier execution history.
- Provider rate limits cannot cause an earlier retry than the provider allows. A retry that
  would exceed the retry deadline ends the occurrence with a recorded failure.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The application MUST execute eligible reminder definitions in the background,
  independently of Telegram polling, and MUST be able to do so without model calls.
- **FR-002**: The application MUST support the stored interval, daily, and weekly schedules.
  It MUST calculate, persist, and advance the next due instant for runnable reminders and
  preserve their cadence across restarts. A reminder without authorization or under a pause
  or hold MUST have no runnable next occurrence.
- **FR-003**: The worker MUST send the saved reminder text only to the private Telegram
  destination within the current authorization scope. Immediately before dispatch, the
  application MUST recheck the reminder state and current actor, bot, destination, and
  authorization. Model output MUST NOT grant permission or choose a destination.
- **FR-004**: A create or resume preview that grants scheduled delivery MUST explicitly
  describe the recurring send and its scope. The user's confirmation MUST authorize only
  that scope. Pause or deletion MUST revoke future dispatch. Existing definitions MUST
  remain unscheduled until separately authorized through an explicit confirmation.
- **FR-005**: The application MUST persist execution history with the task and occurrence
  identities, registered task type, due times, timestamped attempts and outcomes,
  authorization decisions, and safe failure reasons. History MUST distinguish confirmed
  delivery, failure, cancellation, missed work, and outcomes requiring human review.
  Deleting a reminder MUST preserve that evidence without retaining reminder text in history.
  Authorized operators MUST be able to correlate outcomes with the task type after deletion
  so the records can support future evaluation and failure analysis.
- **FR-006**: Each scheduled occurrence MUST have a stable identity across workers, retries,
  and restarts. The application MUST prevent concurrent execution of the same occurrence.
  A worker that loses the right to execute MUST NOT dispatch or overwrite the recorded outcome.
- **FR-007**: Recovery MUST distinguish work that provably never dispatched from work that may
  already have reached Telegram. Confirmed delivery MUST prevent re-execution. An uncertain
  send MUST be verified where possible before retrying. Where verification is unavailable,
  the application MUST record a review outcome, suppress automatic resend, and hold the
  reminder until explicit resume. Resume MUST NOT replay that occurrence.
- **FR-008**: The worker MUST retry only temporary failures with evidence that delivery did
  not occur. It MUST use bounded backoff, honor any provider retry delay, recheck authorization
  before each attempt, and record a final failure when the retry policy is exhausted.
- **FR-009**: The scheduler MUST apply a documented policy for missed and late occurrences
  and advance the persisted schedule without delivering a catch-up burst. The history MUST
  show that skipped work occurred, with a summary allowed for a contiguous gap.
- **FR-010**: The worker MUST support graceful shutdown and structured, correlated diagnostics
  for authorization, dispatch, retry, and recovery. Logs MUST omit credentials and reminder
  text. Review outcomes MUST be identifiable from protected operator records.
- **FR-011**: The worker MUST select a registered handler by task type through a bounded
  execution interface. Scheduling and occurrence recovery MUST work independently of
  handler business rules and task payloads. Registering another handler MUST require no
  change to scheduler logic. This increment MUST execute reminders only. Unknown task
  types MUST produce a safe recorded outcome without an external action.

### Delivery Constraints

- Keep the scheduler and worker within the existing modular monolith, with a background
  entry point independent of the Telegram polling process.
- Use execution history as the starting evidence for future operational memory. Keep
  feedback collection, reflection, AI evaluation, versioned prompts, rules and workflows,
  and self-improvement activation or rollback outside this increment.
- Reuse the PostgreSQL task-management infrastructure and existing QA harness. Include
  automated unit and PostgreSQL integration tests for scheduling, authorization, retries,
  recovery, shutdown, concurrency, and persistence. Simulate delivery failure and uncertainty
  without relying on live Telegram, email, Allegro, or model credentials in automated QA.

### Key Entities

- **Reminder Definition** records the existing task ID, owner, text, schedule, and configured
  state, along with its next due instant when runnable.
- **Delivery Authorization** records a confirmed grant scoped to one reminder, the recurring
  send, and the authorized actor, bot, and private destination.
- **Scheduled Occurrence** identifies one due time for one reminder and records execution
  progress, registered task type, attempts, and outcome. **Missed-Occurrence Summary**
  records the task type and a contiguous skipped period when a per-occurrence record is
  unnecessary.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: With polling stopped and model access unavailable, the controlled walkthrough
  delivers each of the three schedule types exactly once for its selected due instant and
  verifies the correct persisted next due instant. Calendar cases include both daylight-saving
  transitions.
- **SC-002**: Concurrent-claim and restart tests produce zero extra sends for a completed
  occurrence and zero concurrent dispatches for one occurrence. All tested attempts and final
  outcomes can be correlated with the task, task type, and due instant after restart and
  after deletion of the live task definition.
- **SC-003**: The authorization matrix produces zero sends for legacy tasks without a grant,
  paused or deleted reminders, revoked grants, and wrong bot or recipient scope. Resuming
  an authorized reminder produces zero resends of an earlier occurrence.
- **SC-004**: Injected transient, permanent, interrupted, and uncertain failures produce
  the expected retries or terminal outcomes. No test exceeds the attempt or time bound.
  Unverified delivery produces zero automatic resends.
- **SC-005**: A recovery case spanning multiple missed slots produces no catch-up burst,
  records skipped work, and retains the next future due instant. Shutdown tests show no
  new claims after shutdown begins and safe recovery of interrupted work.
- **SC-006**: Captured logs correlate every tested dispatch decision with its occurrence
  and expose zero credential or reminder-content sentinels. Unsupported task types produce
  zero outbound actions. A test-only handler can exercise the same scheduling and outcome
  path without adding domain rules to the scheduler.

## Assumptions

The following product policies were approved at specification review.

- **First run and time zones.** Start intervals one full interval after confirmed create or
  resume. For daily and weekly schedules, use the next strictly future matching local slot
  in the saved time zone. Store due instants in UTC. Skip a nonexistent local slot and record
  it as missed. Use the earlier instant for a repeated local time. Calculate later slots from
  the schedule, independent of delivery time.
- **Missed occurrences.** Consider only the latest unstarted slot after a delay or outage,
  and send it only if it is at most five minutes late. Record older slots as skipped and
  advance to the next future slot. Previously started occurrences are subject to recovery
  and retry rules, with authorization rechecked before dispatch.
- **Retries.** Use at most three send attempts per occurrence, including the first. Wait at
  least 30 seconds before the second attempt and two minutes before the third. Honor a longer
  provider delay within a ten-minute window measured from the first attempt. If the delay
  would exceed that window, record failure instead. A retry never resets the scheduling clock.
- **Duplicates and uncertainty.** Prefer avoiding duplicate messages over guaranteeing
  delivery when the send outcome is unknown. A crash at the dispatch boundary can require
  operator review even if no message was sent. Confirming resume clears the hold for future
  occurrences only.
- **Authorization and operator review.** Preserve Feature 004's single authorized private
  user and confirmed mutations. When confirming a new create or resume, the user must see
  that the preview grants scheduled delivery. A confirmed resume can grant scheduling to
  an already-enabled legacy definition. Execution history is available through protected
  operator records. A new history UI, generalized grant management, email and Allegro
  execution, and persistent conversation history are outside this increment.
