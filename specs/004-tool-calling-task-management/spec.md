# Feature Specification: Tool Calling and Task Management

**Feature Branch**: `004-tool-calling-task-management`
**Created**: 2026-12-14
**Status**: Implemented. Automated validation and the operator-reported creation smoke test passed. Human review remains pending.
**Input**: Manage recurring reminders through natural language and explicit confirmation in private Telegram.

See the [validation and evidence record](quickstart.md) for acceptance checks.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Create and list recurring reminders (Priority: P1)

The authorized user can describe a recurring reminder, review the exact proposed definition,
confirm it, and verify that it is saved.

**Independent Test**: List an empty installation. Propose and confirm an interval, daily, and
weekly reminder. Restart and list again.

1. An empty list is reported plainly. Listing needs no confirmation.
2. A complete create request shows the exact proposed definition and asks for confirmation.
   An intervening list shows no new definition. Successful confirmation returns the stable ID
   after saving. Subsequent lists show each owned task's ID, name, reminder text or monitor
   details, schedule, configured state, and delivery authorization. Lists include paused
   and held tasks, group by type, and automatically use multiple Telegram messages when
   needed. The full task ID distinguishes tasks with the same name.
3. Restarting preserves confirmed definitions and states. Missing, invalid, ambiguous, or
   unsupported schedule details result in clarification or corrective guidance without writes.

### User Story 2 - Pause, resume, and delete an existing reminder (Priority: P1)

The authorized user can review and explicitly confirm a change to an individual reminder.
For duplicate names, the bot shows numbered matching tasks with names, schedules, and
statuses. A number in the next task message selects one for the original operation
within five minutes. The context is bound to the same user and chat. The selected
task still requires the normal confirmation preview and direct `/confirm` reply.

**Independent Test**: Seed two identically named reminders and one uniquely named reminder.
Select by name or ID, inspect the preview, and verify state before and after each confirmation.

1. A unique target produces a preview with the exact operation and task ID. Without confirmation,
   the current definition stays as it was.
2. Confirming pause or resume sets the selected definition to paused or enabled,
   respectively. An already satisfied change reports the current state after confirmation.
   Confirmed deletion removes the selected definition from subsequent lists.
3. An unknown target produces a missing-target response. An exact name shared by multiple
   tasks offers numbered choices. An unclear name prompts for an exact name or ID. A task
   that disappears before selection or confirmation is reported missing.

### User Story 3 - Confirm changes safely (Priority: P1)

The authorized user can approve one exact preview. Questions, negations, and unclear messages
cannot change application state.

**Independent Test**: Deliver questions, negations, mixed requests, spoofed model calls,
and invalid confirmations. Then confirm a valid preview and attempt to reuse it.

1. The application requires an explicit confirmation of the exact preview from the same
   authorized user and private chat. A confirmation never reaches the model. A standalone
   “yes” or confirmation of a different preview cannot authorize the proposed change.
2. Wrong-user, wrong-chat, missing, expired, malformed, tampered, and replayed confirmations
   cause zero task changes. Replayed confirmations, replayed proposals, and concurrent duplicate
   deliveries never create extra tasks. Confirmation previews expire after five minutes.
3. Questions, negations, ambiguous or mixed requests, invalid proposals, and exceeded
   processing limits cause zero changes to task definitions, confirmation state, or receipts.
   Authorized listing remains available. Unauthorized access stays silent.
4. A failed or uncertain write yields a safe result and next step. Task replies use saved
   states and committed outcomes and never claim reminder execution or delivery.

### Edge Cases

- A user confirms by replying directly to the bot's preview with `/confirm`. Each confirmation
  applies to that preview. Prospective changes and clarifications can be described in ordinary text.
- An accepted confirmation is single-use even if execution fails. For a known failure, request a
  new preview. For an uncertain result, list the tasks before deciding whether to request another.
- A restart invalidates outstanding previews. Replaying a confirmed create after restart or
  after deletion cannot recreate its reminder. Two independently confirmed requests can create
  reminders with the same name.
- If Telegram reply delivery is uncertain, there is no automatic resend. A new list request can
  verify saved state.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The configured user MUST be able to create and list recurring reminders using
  natural language in the authorized private Telegram chat. Listing MUST require no confirmation.
- **FR-002**: The configured user MUST be able to pause, resume, and delete an individually
  identified reminder using natural language followed by explicit confirmation.
- **FR-003**: The system MUST retain confirmed reminder definitions, IDs, and states across
  application restarts. A deleted definition MUST remain absent.
- **FR-004**: The system MUST ask for clarification when requested actions, parameters, or targets
  are ambiguous or incomplete. Questions, negations, and ambiguous requests MUST leave
  application state unchanged. Unsupported schedules, invalid parameters, and missing targets
  MUST receive safe guidance without writes.
- **FR-005**: Application code MUST enforce the existing private-user authorization and
  provider opt-in. Authorization and confirmation MUST be independent of model decisions.
- **FR-006**: One original request MUST cause at most one committed mutation or confirmed
  no-op, including after update redelivery, concurrent handling, application restart, or
  deletion of a created reminder.
- **FR-007**: Replies MUST reflect the application result and confirm successful changes only
  after durable completion. Enabled and paused describe configuration. Replies MUST NOT
  claim reminder execution or delivery.
- **FR-008**: The application MUST bound interpretation work per update. It MUST reject
  unsupported operations and invalid arguments and prevent arbitrary code or SQL execution.
- **FR-009**: The application MUST protect credentials and record timestamped, correlated
  authorization, confirmation, and execution outcomes without sensitive contents.
- **FR-010**: Automated unit and database integration tests MUST cover authorization,
  confirmation, ambiguity, replay, invalid parameters, durable state, and failures in the
  existing quality workflow.
- **FR-011**: Every create, pause, resume, or delete MUST require an explicit, single-use
  confirmation of the exact proposed operation, validated arguments, user, and private chat.
  The application MUST enforce expiry and replay protection before executing a mutation.
- **FR-012**: The user MUST be able to define an interval in positive whole minutes or hours,
  daily at a specified local time, or weekly on one named weekday at a specified local time.
  Daily and weekly schedules require an explicit time zone.
- **FR-013**: The registry and executor MUST support future tools through registered schemas,
  authorization, read/write classification, and handlers, independent of Telegram, OpenAI,
  and task-specific rules. Email and Allegro operations remain outside this feature.

### Key Entities

- **Reminder Definition** records a stable ID, name, reminder text, schedule, and enabled or
  paused configuration.
- **Confirmation Preview** is a short-lived review of an exact proposed change, bound to the
  requesting user and chat. The application associates explicit consent with one preview.
- **Mutation Receipt** records a committed mutation request and prevents its original delivery
  from applying a second change.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: An authorized scripted walkthrough completes all five operations and creates
  all three schedule types. All shown task states match the requested and confirmed changes
  across restarts. Listing requires zero confirmations.
- **SC-002**: Replays of the same original request or confirmation, concurrently, after restart,
  and after deletion, add zero extra definitions and cause zero extra mutations.
- **SC-003**: Every denied, ambiguous, malformed, unsupported, or over-limit case in the
  acceptance matrix produces zero task changes. Questions, negations and ambiguous requests
  leave confirmation state and receipts unchanged. Denied chat input produces zero provider and
  task storage calls.
- **SC-004**: Injected failure before durable completion produces zero success confirmations.
  The walkthrough produces zero claims that reminders run or are delivered.
- **SC-005**: Captured diagnostics link every tested operation and permission decision to its
  request and expose zero credentials, confirmation material, or reminder-content sentinels.
  The quality and durable-storage tests run without live messaging or AI credentials.
- **SC-006**: Each proposed mutation changes state zero times before explicit confirmation and
  at most once afterward. Invalid, stale, and mismatched confirmations make zero changes and
  zero model calls. The same confirmation cannot be used after a failed execution attempt.

## Assumptions

- One request manages one target. A clarification can be answered by restating the full
  request. Names need not be unique. Task management remains an operator opt-in mode.
- The five-minute window starts at the time Telegram received the proposal request.
  Confirmation previews are invalidated on restart. Interval schedules store a duration;
  determining the first occurrence and DST and downtime behavior belongs to a future scheduler.
- Scope ends at saving definitions. Scheduled execution and delivery, email and Allegro
  operation, external business actions, persistent conversation history, multi-user operation,
  and agent frameworks are outside this increment.
