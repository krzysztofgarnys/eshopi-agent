# Feature Specification: LLM Integration

**Feature Branch**: `003-llm-integration`

**Created**: 2026-12-13

**Status**: Implemented and validated. Human review before merge remains pending.

See the [verification record](quickstart.md#verification-record) for automated evidence and
operator-reported smoke test results.

**Input**: Add AI-generated conversational replies to the existing private Telegram bot.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Have a short conversation (Priority: P1)

The authorized user can ask a question in private and send a follow-up that uses recent context.

**Independent Test**: Script a two-message conversation and inspect the requests and replies
using a mocked provider.

**Acceptance Scenarios**:

1. With provider use enabled, a valid private text from the configured user produces one plain
   text AI reply in the same chat.
2. Follow-up requests include the configured system instruction and bounded recent successful
   turns. Restarting starts with empty history.

### User Story 2 - Control what leaves Telegram (Priority: P1)

Only eligible messages from the configured user may be shared with the configured provider.

**Independent Test**: Mock the provider and deliver denied, unsupported, command, and disabled
cases. Assert the exact provider call count and unchanged conversation history.

**Acceptance Scenarios**:

1. Unauthorized users, non-private chats, incomplete updates, and unsupported input cause
   zero provider calls and retain Feature 002's silent behavior.
2. The authorized `/start` command still returns `eshopi-agent is ready.` without a provider
   call or history change.
3. When provider use is disabled, ordinary authorized text retains the existing
   `Message received.` acknowledgment and causes zero provider calls.

### User Story 3 - Recover from model failures (Priority: P2)

The user receives a predictable message when generation fails and can continue talking to the bot.

**Independent Test**: Simulate timeouts, service failures, empty output, and a subsequent success.

**Acceptance Scenarios**:

1. A failure returns a safe fixed fallback to the same authorized private chat. It does not
   stop the bot, trigger automatic provider retries, or add a failed turn to history.
2. If enabled configuration is invalid, text receives the same fallback with no provider call.
   `/start` remains usable. Logs record safe event categories without keys or message content.

### Edge Cases

- Oversized input receives a safe length notice without transmission or history changes.
- A response with no usable text triggers the fallback. Oversized responses are shortened
  within the chat limit.
- If Telegram delivery is rejected or uncertain, do not add the turn or replay the send.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Generate a bounded plain-text reply for eligible Telegram text and send it only to
  the same authorized private chat.
- **FR-002**: Allow the operator to configure a system instruction. Apply it consistently to
  each request without mixing it with user messages.
- **FR-003**: Keep only a bounded set of recently delivered user and assistant pairs in memory.
  Do not persist history or retain a turn unless its reply is confirmed sent.
- **FR-004**: Enforce the existing authorization and input checks before any provider call.
  Require explicit operator opt-in for provider data sharing. Disabled mode preserves the
  fixed acknowledgment. `/start` keeps its existing behavior in every mode.
- **FR-005**: Use a finite generation deadline. Handle timeouts, configuration failures, and
  unusable responses with a safe fallback while keeping Telegram polling alive.
- **FR-006**: Keep credentials out of prompts and logs. Record only content-free diagnostics.
  Preserve safe audit identifiers. Omit raw updates, conversation bodies, system instructions,
  and provider error details.
- **FR-007**: Verify replies, context bounds, denials, fallback, and recovery with mocked calls
  in the existing credential-free QA workflow.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Two authorized text turns produce exactly two correct mocked replies in the same
  chat. The second request contains the first delivered pair and the configured instruction.
- **SC-002**: Zero provider calls and zero history changes across the denied, unsupported,
  oversize, disabled, and `/start` test cases. The authorized `/start` reply matches Feature 002.
- **SC-003**: After a sequence exceeding the configured retention limit, the oldest pairs are
  evicted. Failed generation and unconfirmed delivery add zero pairs, and restart clears all pairs.
- **SC-004**: Timeout, provider error, empty reply, and invalid settings return a safe fallback
  in the relevant cases. A later message and `/start` still work. Captured logs expose zero
  secret or conversation sentinels. The existing quality suite passes without credentials.

## Assumptions

- One authorized Telegram user and one process remain in scope. Requests are handled in order.
- Provider inference and the reply to the originating chat are the only external operations
  introduced or exercised by this feature. Generated text cannot trigger any action.
- No persistent memory, PostgreSQL, tool calling, task management, or other external actions.
