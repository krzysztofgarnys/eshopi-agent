# Feature Specification: Email Integration

**Feature Branch**: `006-email-integration`

**Created**: 2026-12-15

**Status**: Implemented and locally verified. Human review and the remaining live
smoke checks are pending. See the [live smoke test record](quickstart.md#live-smoke-test-record).

**Input**: Configure recurring IMAP monitoring in natural language for multiple securely
provisioned email accounts. Persist progress, detect duplicates, and notify through Telegram.

## User Scenarios & Testing *(mandatory)*

### Account inventory

The authorized user can ask to list email accounts in English or Polish. The read-only
`list_email_accounts` tool needs no confirmation. It lists every registered alias,
host, port, and enabled or disabled status, including accounts with no monitors. It
lists only the requesting owner's associated monitors, with their schedules, status,
saved AI classification mode, and effective delivery authorization. A stale grant
generation is reported as **Reauthorization required**. Long lists are split into
Telegram messages. The bot reads only account metadata and never selects or displays
IMAP usernames, passwords, ciphertext, or encryption keys.

### User Story 1 - Authorize monitoring for a connected account (Priority: P1)

The operator connects email accounts outside Telegram. The authorized user can then ask
in Telegram to monitor a named account on a recurring schedule and confirm the exact grant.

**Why this priority**: The user must be able to delegate mailbox access without sharing
credentials in a conversation or granting access to the wrong account.

**Independent Test**: Provision two test accounts with different aliases. Create and
confirm one monitor for each, then list, pause, resume, and delete either monitor by name.

**Acceptance Scenarios**:

1. **Given** two provisioned accounts, **when** the user asks to monitor “Shop” every
   15 minutes, **then** the bot previews the resolved account, schedule, read scope, and
   private notification scope. The monitor becomes eligible only after confirmation and
   a committed change.
2. **Given** an ambiguous alias, task, or schedule, **when** the user requests a change,
   **then** the bot asks for clarification and changes no state. An unauthorized user,
   a group chat, or a stale, altered, or replayed confirmation grants no access.
3. **Given** monitors for two accounts, **when** the user confirms a pause or delete for
   one, **then** future access and notification for that monitor stop at the authorization
   boundary and the other monitor keeps its own state. Resume requires confirmation and
   shows whether saved progress will be used.
4. **Given** an account whose credentials were rotated without changing its identity,
   **when** it next executes with the replacement credential, **then** monitoring keeps
   its existing progress. Changing the mailbox identity or disabling the account stops
   future access under the old grant.
5. **Given** an existing account, enabled or disabled, **when** the operator provisions
   the same endpoint and login under another alias or tries to assign its credential
   reference to another account, **then** provisioning is denied without changing either
   account or contacting the mailbox.

### User Story 2 - Receive new-mail notifications without duplicate alerts (Priority: P1)

The user receives a private notification when an authorized inbox has new mail, while the
worker runs independently of the Telegram conversation.

**Why this priority**: Scheduled monitoring is only useful if notifications represent
new mail and remain reliable across retries and restarts.

**Independent Test**: Establish a baseline with existing messages, add new messages to
two accounts, then run due occurrences with polling stopped and model access unavailable.
Repeat the observations after a restart and with concurrent workers.

**Acceptance Scenarios**:

1. **Given** existing mail at the first successful authorized check, **when** the worker
   establishes the baseline, **then** it sends no notification for those messages and
   uses the saved baseline on later runs.
2. **Given** new messages in two monitored inboxes, **when** the checks run, **then** the
   user receives account-specific counts in the authorized private chat. A check with
   no new mail sends no notification.
3. **Given** the same messages are observed again after overlap, restart, or retry,
   **when** workers reconcile the saved progress and notification outcomes, **then**
   each message contributes to at most one acknowledged notification for its account.
   The same message identity value in a different account does not suppress its alert.
4. **Given** a mailbox backlog larger than a run can process, **when** monitoring continues
   across subsequent runs, **then** processing stays within a documented bound and
   eligible messages remain discoverable until handled.

### User Story 3 - Recover visibly from a mailbox or delivery failure (Priority: P2)

The operator can identify an account that needs attention and recover it without re-alerting
earlier mail or disrupting other accounts.

**Why this priority**: Account outages, mailbox resets, and uncertain Telegram deliveries
need different responses to protect both continuity and privacy.

**Independent Test**: Inject a temporary IMAP failure, revoked credentials, a mailbox
identity reset, and an ambiguous Telegram send while a second account remains healthy.

**Acceptance Scenarios**:

1. **Given** a temporary IMAP outage, **when** the check resumes after bounded retries
   or a later occurrence, **then** it continues from its last durable progress and the
   other account still runs.
2. **Given** invalid credentials, an untrusted connection, or a changed mailbox identity,
   **when** monitoring detects the condition, **then** it records a safe reason and holds
   the affected monitor for operator attention. An authorized reset establishes a new
   baseline without notifying for mail already present at that point.
3. **Given** a notification may have been sent without durable confirmation, **when** the
   worker recovers, **then** it records the uncertainty and holds the affected monitor.
   Unresolved sends are not automatically repeated. An explicit resume can authorize
   future alerts without replaying the uncertain batch.

### Edge Cases

- Baseline selection must leave messages arriving after the recorded boundary eligible.
- A message that disappears before it can be observed cannot be reported. Changes in read
  status do not make a previously seen message new again.
- Pause, delete, or account disable prevents dispatch that has yet to be authorized.
  An operation already dispatched may finish and is recorded as such.
- A create or resume that would enable a second monitor for the same account is
  rejected with an explanation and leaves both monitors unchanged.
- Identical-looking mail in separate inboxes is reported independently. The same content
  appearing as a new message in the same inbox is a separate arrival.
- Outages can skip scheduler ticks. The next eligible check uses saved mailbox progress,
  so a skipped tick does not by itself discard available mail.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Support at least two separately provisioned IMAP accounts for the existing
  authorized user. Each account has a unique nonsecret alias, a stable identity, and
  isolated progress and failure status. Reject duplicate registrations for the same
  normalized host, effective port and exact login, even under a different alias
  or when the original account is disabled.
- **FR-002**: Provision, rotate, and disable credentials through a protected operator
  channel outside Telegram and LLM conversations. Restrict credential access to the
  components that need it. Keep secrets out of conversational flows, prompts, source
  control, task data, application history, and diagnostics. Bind each credential
  reference to one account identity. Disabling an account does not free its reference
  for reuse by another account. Rotation replaces the secret for the same reference.
- **FR-003**: Let the authorized user create, list, pause, resume, and delete recurring
  monitoring tasks in natural language. Use the existing interval, daily, and weekly
  schedules. Lists distinguish saved configuration, authorization, and holds. Ambiguous
  or unauthorized requests cause no mutation, and success requires a committed change.
- **FR-004**: Enforce the existing scoped, single-use confirmation policy in application
  code. The monitor grant identifies the account, read-only inbox operation, allowed
  notification data, bot, and private destination. Recheck current permissions before
  each external operation. An active grant covers scheduled checks without further
  confirmation per occurrence. Changing the account identity requires new authorization.
- **FR-005**: Check only the approved inbox over an encrypted IMAP connection with
  validated server identity. Read only information needed to identify new arrivals.
  Monitoring must leave message flags, folders, and mail contents unchanged. Scheduled
  checks must work with Telegram polling stopped and without model access.
- **FR-006**: Save an initial mailbox boundary and alert only on arrivals after it.
  Preserve progress, pending notifications, and outcomes across restarts. A pause and
  resume retain progress. A new monitor created after deletion starts at a new baseline.
  An unexpected mailbox identity change requires review before resetting progress.
- **FR-007**: Deduplicate by account, inbox, and stable mailbox message identity.
  Coordinate concurrent work and ensure a restart cannot repeat an acknowledged
  notification or abandon eligible work solely because progress advanced.
- **FR-008**: Send a count of newly detected messages with the nonsecret account alias
  to the authorized private Telegram chat. An empty check stays silent. The worker does
  not fetch, retain, or send bodies, subjects, sender addresses, or attachments, and
  does not send mailbox data to a model.
- **FR-009**: Bound search, notification batches, and transient retries. Defer excess
  eligible work to subsequent checks. A failure or backlog on one account must allow
  healthy accounts to progress.
- **FR-010**: Persist safe, correlated outcomes and actionable hold reasons. Record
  successful notification only after confirmed delivery evidence is stored. After an
  ambiguous send, verify delivery where possible and otherwise require operator review.
  Never automatically resend an unresolved batch.

### Delivery Constraints

- Reuse the existing scheduler, task management, and registered handler infrastructure.
  Keep email behavior in its handler and preserve the `bot/`, `worker/`, and `shared/`
  dependency boundaries. Existing reminders retain their behavior.
- Keep credentials and mail contents outside execution evidence. Record only information
  needed for authorization, progress, deduplication, notification correlation, and recovery.
- Automated coverage must include account isolation, authorization denials, credential
  handling, restarts, concurrency, failures, bounded processing, and reminder regression.
- Keep message discovery independent of notification formatting and scheduling so a
  future, separately authorized AI classifier can use the mailbox integration without
  expanding this feature's access or retention.

### Key Entities

- **Email account**: Stable account identity, nonsecret alias, approved connection
  settings, credential reference, and enabled state.
- **Monitoring task and grant**: Target account, schedule, lifecycle, and authorized
  read and notification scope.
- **Mailbox progress**: Identifies the inbox and its current identity namespace and
  records the baseline and durable progress.
- **Notification evidence**: Correlates the eligible message identities, attempt, and
  delivery outcome or review reason without storing mail contents.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: A scripted two-account walkthrough creates and lists both monitors, pauses
  and resumes one, and deletes it without changing the state of the other. Provisioning
  attempts with a duplicate endpoint and login or another account's credential reference
  produce zero additional account records.
- **SC-002**: With three existing messages and two later arrivals per test account, a
  controlled run reports exactly two new messages per account, zero existing messages,
  and zero alerts on the next empty check. The worker runs with polling and model access off.
- **SC-003**: Overlapping checks, restarts, and retries generate zero duplicate alerts
  for acknowledged mail, preserve all still-eligible messages in the fixture, and
  produce zero automatic resends for an unresolved send.
- **SC-004**: In the authorization and privacy test matrix, denied actions produce zero
  mailbox operations or notifications outside scope. Seeded credentials and message
  contents appear zero times in Telegram output, model requests, logs, or task history.
- **SC-005**: With one account failing and another healthy, the healthy account reports
  new mail on its scheduled check. A backlog spanning at least two bounded runs
  completes without duplicates. A mailbox reset produces a visible hold and no
  historical alert on reauthorization.

Acceptance evidence is recorded in the [verification record](quickstart.md#verification-record).

## Assumptions

- This feature extends the product vision's one-mailbox MVP baseline to multiple
  accounts for one user. Monitoring precedes the separate vision for AI triage.
- Initial compatibility is accounts supporting password or app-password IMAP
  authentication over a validated encrypted connection. Provider-specific OAuth
  onboarding requires an explicit scope decision if a target account needs it.
- The first release monitors `INBOX`, with one enabled monitor per account.
  The operator provisions accounts through a protected channel. Telegram instructions
  select a provisioned alias and schedule rather than creating mailbox connections.
- Count-only notifications and a first-check baseline are approved privacy and startup
  defaults. A resumed monitor may report mail that arrived while paused, using its
  saved boundary and normal processing limits.
- AI classification, filters driven by the model, reply suggestions, automatic replies,
  outbound email, and mailbox writes are outside this feature.
