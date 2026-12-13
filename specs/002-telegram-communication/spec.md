# Feature Specification: Telegram Communication

**Feature Branch**: `002-telegram-communication`

**Created**: 2026-12-13

**Status**: Approved for implementation

**Input**: Establish secure private Telegram communication for one configured user.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Confirm private communication (Priority: P1)

The authorized user can start the bot and confirm that it receives ordinary text.

**Independent Test**: Send `/start` and two different text messages from the configured account
in a private chat.

**Acceptance Scenarios**:

1. Given the configured user in a private chat, when they send `/start`, the bot responds once
   with `eshopi-agent is ready.`.
2. Given the same user and chat, when they send ordinary text, the bot responds once per
   delivered update with `Message received.` and never repeats their message content.

### User Story 2 - Enforce the private access boundary (Priority: P1)

The configured user can rely on the bot to ignore updates outside the permitted identity and chat.

**Independent Test**: Deliver private messages and commands from another user, group updates
from the configured user, and updates with missing sender or chat information.

**Acceptance Scenarios**:

1. Unauthorized, non-private, and incomplete updates cause zero outbound replies or disclosures
   and never invoke the application response policy.
2. Non-text messages, edited updates, and unsupported commands cause zero replies.

### User Story 3 - Operate and diagnose the bot (Priority: P2)

The operator can start and stop service and diagnose failures without exposing credentials.

**Independent Test**: Exercise valid and invalid configuration, a communication failure, and
controlled shutdown with a simulated Telegram connection.

**Acceptance Scenarios**:

1. Missing or invalid settings cause an unsuccessful startup with a safe diagnostic before
   opening a Telegram connection. A provider-rejected credential also fails startup with a
   safe diagnostic.
2. A transient polling failure permits service recovery. A persistent startup failure ends
   startup, and shutdown stops polling and releases resources.
3. An uncertain reply outcome is recorded safely and is never automatically resent when the
   first outcome cannot be verified.

### Edge Cases

- A matching numeric sender ID in a group still receives no response.
- A missing sender, missing chat, empty text, or unsupported update causes no reply.
- A missing or malformed configured ID never falls back to authorizing another user.
- Repeating the same text in a new message still produces its own acknowledgment.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Receive ordinary text messages and `/start` through Telegram.
- **FR-002**: Allow only the configured numeric Telegram user ID in private chats. Recheck the
  permission and reply target immediately before a send. Silently ignore denied or incomplete
  updates without exposing internal information or invoking the application response policy.
- **FR-003**: Return the two fixed responses defined in US1. Do not echo message content.
- **FR-004**: Ignore unsupported commands, non-text messages, empty text, and edited updates.
- **FR-005**: Require a bot credential and exactly one valid positive numeric user ID before
  connecting. Fail safely on invalid configuration or a permanent startup failure.
- **FR-006**: Support graceful shutdown and distinguish transient polling errors, terminal errors,
  and uncertain reply delivery. Use bounded local backoff only for transient polling errors and
  respect provider rate-limit delays. Never automatically resend an unverified reply.
- **FR-007**: Keep credentials out of logs, prompts, source control, and messages. Record safe
  lifecycle and update outcomes with a timestamp, actor when known, operation, result, and
  correlation identifier. Omit message bodies and raw provider exceptions from logs.
- **FR-008**: Verify success, denial, and error paths with automated tests that run without live
  credentials. Document a separate manual smoke test with a real bot.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: One authorized `/start` and two ordinary texts produce exactly the three expected
  replies without echoing input.
- **SC-002**: The automated denial and unsupported-input matrix produces zero outbound calls.
- **SC-003**: Missing or invalid configuration, permanent startup failure, transient polling
  recovery, controlled shutdown, and uncertain send each produce the expected outcome in the
  automated suite. Captured diagnostics contain zero credential values or raw message bodies.
- **SC-004**: Existing repository quality checks and mocked Telegram tests pass with zero real
  credentials or Telegram network calls. One separate live smoke walkthrough demonstrates start,
  acknowledgment, a denied update, and shutdown.

## Assumptions

- One operator configures and runs one bot instance. Launching with the configured identity is
  explicit authorization to poll and reply within that private-chat scope. Changes take effect
  on restart.
- Telegram supplies sender and chat metadata. Text, usernames, and display names do not grant
  authorization.
- Replies are immediate. Durable delivery tracking and cross-restart deduplication are outside
  this feature. The bot may receive upstream pending updates after restart. Direct replies with
  uncertain delivery are left for operator review.
- Out of scope are LLM integration, PostgreSQL, task management, email monitoring, and additional
  messaging platforms.
