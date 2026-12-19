# Feature Specification: Conversational Context and Automatic Result Delivery

**Feature Branch**: `011-conversational-result-delivery`

**Created**: 2026-12-19

**Status**: Approved with the proposed MVP defaults

**Input**: Let the authorized Telegram user manage email replies in Polish or English
without copying internal references or polling asynchronous results.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Receive results automatically (Priority: P1)

The user asks to see recent email for an authorized mailbox or requests a draft or
revision. The app acknowledges the request and delivers its result to the same private
chat when it finishes. A failed operation produces a brief, safe explanation. After
the user confirms a send, the chat receives the final status when it becomes available.

**Why this priority** — The user can leave the chat and return to the outcome.

**Independent Test** — Request discovery and drafting against synthetic mail. Complete
the operations out of order and restart the app before delivery of one result. Observe
the resulting messages without issuing a status lookup.

**Acceptance Scenarios**

1. **Given** a mailbox discovery or draft request completes successfully, **when** its
   result is ready, **then** the authorized chat receives a bounded result identifying
   the request and mailbox. The user can act on its items directly.
2. **Given** a draft attempt fails or a confirmed reply reaches a terminal delivery
   outcome, **when** the result is reported, **then** the chat receives a safe
   explanation or the appropriate Feature 009 delivery status. SMTP acceptance,
   definitive failure and uncertainty remain distinct.
3. **Given** a result is ready and its delivery has yet to start, **when** the app
   restarts or competing workers try to deliver it, **then** the authorized chat
   receives at most one automatic notification for that operation.
4. **Given** posting may have succeeded but the app cannot verify it, **when** the
   app recovers, **then** it records the uncertainty and sends no automatic duplicate.
   The operation remains accessible through the existing status or review flow.

### User Story 2 - Continue a conversation without UUIDs (Priority: P1)

The user can say “reply to the first email,” “draft a reply to this message,”
“show the latest reply,” or “make it shorter.” They can use the equivalent Polish
phrases and can continue a recent workflow after a restart.

**Why this priority** — Users can refer to the messages and drafts they recognize.

**Independent Test** — Use two mailboxes with same-subject originals. Request their
lists, reply directly to one result with a selection, restart the app, and revise the
selected draft. Exercise the same journeys in English and Polish.

**Acceptance Scenarios**

1. **Given** a visible list with stable ordering, **when** the user replies to it with
   “reply to the first email” or “odpisz na pierwszy e-mail,” **then** the app selects
   the first item of that list within its authorized mailbox.
2. **Given** one identifiable draft is in focus, **when** the user says “make it
   shorter” or “skróć tę odpowiedź,” **then** the app requests a revision of that
   draft. The wording can change while the permitted business facts and addressing
   remain governed by Feature 010.
3. **Given** two plausible lists or drafts, or an expired or stale reference,
   **when** the user makes an unanchored request, **then** the app offers current
   choices or asks for a fresh selection. It takes no action on a guessed target.
4. **Given** recent valid context was saved, **when** the app restarts, **then** the
   user can continue with the same references. A result from an earlier request
   arriving later cannot silently take focus from a more recent user selection.

### User Story 3 - Manage and send drafts with safe controls (Priority: P1)

The user reviews, revises, discards or requests to send a draft using plain language
or buttons. A send action opens the complete Feature 010 preview. The user confirms
the exact reviewed draft directly before anything enters the SMTP queue.

**Why this priority** — Common actions become easier while the user retains control
over external mail.

**Independent Test** — Use a saved synthetic draft. Open it through a button, revise
it, try its earlier buttons and preview, and confirm the current send. Replay the send
confirmation and revoke mailbox authorization in a separate run before SMTP submission.

**Acceptance Scenarios**

1. **Given** a current result or draft view, **when** the user selects its inline
   review, revise, discard or send action, **then** the app uses the displayed
   target and revision. If revision instructions are needed, it requests them
   with that draft in focus. Discard retains Feature 010's confirmation behavior.
2. **Given** a send action was selected, **when** the user sees the complete preview
   but has yet to confirm it, **then** no email job exists for that action. A direct
   valid confirmation queues the reviewed email once, including under replay.
3. **Given** the draft is edited, regenerated, discarded, expired or queued, or the
   relevant authorization changes, **when** an earlier context reference, button or
   confirmation is used, **then** the stale action has no effect. If still authorized,
   the user can request a current view or fresh preview.
4. **Given** an unauthorized user, chat or bot receives a forwarded result or attempts
   to activate a control, **when** the app evaluates the request, **then** it discloses
   no protected result and performs no action.

### Edge Cases

- Results can complete out of order. An ordinal always refers to the order shown
  in its source list, even if newer messages have arrived. “The latest reply” uses
  the newest eligible draft in the named or currently selected mailbox. If mailbox
  scope is unclear and several drafts qualify, ask the user to choose.
- Empty results, provider refusals, expired results and revoked grants get clear,
  safe feedback. The app withholds mailbox or draft details when access is lost.
- If an earlier operation is still pending, a follow-up distinguishes that request
  from any open draft and avoids a second accidental generation.
- The confirmation window and queued delivery deadline remain separate. Earlier
  previews cannot authorize a revised draft, even if Telegram still displays them.
- Receiving a result or clicking a control cannot start a second SMTP submission.
  Existing handling of uncertainty and pre-submission revocation applies.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Automatically report terminal outcomes for recent-email discovery,
  draft generation, revision, and reply delivery in the private chat that initiated
  each request. Preserve Feature 010's status and review commands as fallbacks.
- **FR-002**: Persist notification outcomes across restarts. Allow a ready notification
  whose dispatch has yet to start to be delivered after restart. Concurrent processors,
  repeated updates and uncertain acknowledgements must not duplicate automatic
  notifications or rerun the underlying operation.
- **FR-003**: Persist bounded conversational state for the authorized actor, private
  chat and bot. Store the references and ordering needed to continue the reply
  workflow, along with a current selection and any bounded clarification state.
  Expire invalid or inactive context and avoid retaining raw email or arbitrary chat
  transcripts as context.
- **FR-004**: Understand English and Polish requests to discover email, generate,
  review, revise, discard and send a reply. Handle ordinals, direct replies to
  results, a recent relevant draft and revision instructions without requiring
  manual UUID entry. Return prompts, labels and outcomes in the interaction language.
  Keep the draft's language governed by Feature 010 and the user's explicit override.
- **FR-005**: Resolve references against the visible list or draft and current scoped
  state. Clarify ambiguity with safe current choices. Never substitute a different
  target for a stale selection or let a late background result retarget a user action.
- **FR-006**: Offer inline controls for selecting a discovered email and for common
  draft actions, including review, revision, discard and opening a send preview.
  Bind controls to the initiating scope and applicable draft revision. Reject foreign,
  tampered, stale and replayed mutations.
- **FR-007**: Preserve Feature 010 mailbox access and reply-AI permissions, Feature 009
  sender authorization, and role isolation. Recheck applicable permissions before
  resolving a target, showing protected content, executing a draft operation, enqueuing
  mail or submitting it. After revocation, withhold protected details and provide only
  safe feedback to the originating authorized chat.
- **FR-008**: Require a separate, direct confirmation of the exact current sender,
  recipient, subject, body and validated thread before queueing a reply. Use the existing
  five-minute preview window, separate 15-minute delivery deadline, and one-time SMTP
  submission safeguards.
- **FR-009**: Treat email content, model output and callback data as untrusted.
  Interpretation may suggest an intent or revision but cannot grant permissions,
  choose an unauthorized target, bypass confirmation, or introduce unsupported
  business facts. Exclude credentials and raw provider errors from notices, context
  and logs. Keep operation, result and delivery outcome traceable using safe metadata.
- **FR-010**: Keep Feature 010 literal commands and identifiers valid and preserve
  ordinary Feature 009 sends, email monitoring and classification. Make scoped
  context and result delivery reusable by future workflows through clear boundaries.
  Ship email replies as the only new workflow using those capabilities.
- **FR-011**: Provide automated and PostgreSQL integration coverage for the core
  journeys, restart, concurrency, notification failures, permission denials, stale
  references and compatibility. Provide a manual E2E smoke procedure and record
  live outcomes only when verified.

### Key Entities

- **Conversation context** — Recent, scoped lists, focus and clarification state
  used to resolve the authorized user's follow-ups.
- **Displayed reference** — A binding from a chat result, ordinal or action to one
  mailbox item or draft revision.
- **Operation result** — The safe terminal outcome of an explicit request and its
  link to the source mailbox, draft or delivery job in the originating scope.
- **Result notification** — The state of reporting one operation's outcome to the
  authorized chat, including a durable record of possible dispatch.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In a healthy smoke run, discovery, draft generation, revision and
  confirmed reply delivery each produce one automatic terminal result, with zero
  manual polling requests. A forced operation failure produces one safe notification.
- **SC-002**: A scripted English and Polish walkthrough completes discovery, draft,
  review, revision, discard and confirmed send with zero copied UUIDs. A valid
  contextual follow-up still works after a restart.
- **SC-003**: In a two-mailbox fixture with matching subjects and out-of-order results,
  anchored selections resolve to the displayed original. Ambiguous, foreign, expired
  or stale selections cause zero unintended actions.
- **SC-004**: Replayed controls and competing workers produce zero duplicate
  automatic notifications and zero duplicate SMTP submissions. Uncertain notification
  delivery produces zero automatic reposts.
- **SC-005**: Unconfirmed sends, older revisions and requests revoked before the SMTP
  submission boundary cause zero unauthorized submissions. Existing command, email
  monitoring and classification regression suites pass.

## Assumptions

- The first release applies persistent context to the email-reply workflow in the
  existing authorized private chat. Context expires after 24 hours of inactivity
  and cannot extend the lifetime of an underlying reference or approval.
- Automatic results apply to reply operations requested after the feature is
  enabled, including operations initiated through Feature 010 commands. Existing
  scheduled alerts continue through their current flows. Historical results remain
  available through existing lookup commands.
- A send button opens a preview. Final send approval remains a direct reply with
  `/confirm` to that exact preview. Replying to a result or selecting an inline
  control can explicitly set focus for subsequent contextual instructions.
- A potentially dispatched but unverified notification is left for review. A user
  may still request the saved result. Automatic error recovery and retry of a
  failed operation are outside the MVP.
- Autonomous email sending, a Universal Skill Registry, a Prompt Improvement
  Agent, Allegro and Apilo integrations, long-term semantic memory and a vector
  database are outside the MVP.
