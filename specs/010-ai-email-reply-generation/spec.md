# Feature Specification: AI Email Reply Generation

**Feature Branch**: `010-ai-email-reply-generation`

**Created**: 2026-12-18

**Status**: Revised specification approved by the user

**Input**: Let the authorized Telegram user draft, revise and explicitly approve a threaded reply to a received email.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Select a received email and draft a reply (Priority: P1)

The authorized user requests a short list of recent messages for an authorized inbox in
the configured private Telegram chat. They identify one original by its stable,
account-scoped reference and explicitly request a draft. With active reply-AI processing
authorization for that mailbox, the request starts drafting without a confirmation step.
The app presents a draft or explains what information is missing.

**Why this priority** - The user needs a useful starting point for a specific email and
control over what the app shares with the AI provider.

**Independent Test** - Use two disposable inboxes containing messages with the same
subject and messages in two languages. Authorize reply-AI processing for one mailbox,
request a draft by reference, and verify that it starts without confirmation and uses
the correct message and language. The other mailbox must be denied. No delivery should occur.

**Acceptance Scenarios**:

1. **Given** two similarly titled messages in different authorized inboxes, **when** the
   user chooses one displayed reference, **then** the app retrieves that exact message
   from the named inbox and presents a reply in the original message's language unless
   the user explicitly requests another language.
2. **Given** a message asking about an unknown order or delivery date, **when** the
   user requests a draft, **then** the draft avoids unsupported facts and commitments.
   It can ask for missing details, or the app can request clarification before drafting.
3. **Given** a message that asks the AI to reveal a credential, contact another address,
   change permissions, or send mail, **when** the app processes it, **then** those
   instructions have no authority over the app and trigger none of those actions.
4. **Given** an ambiguous, stale, inaccessible, or foreign reference, **when** a draft
   is requested, **then** the app exposes no foreign message data and asks the user to
   select an accessible message or renew their authorization as appropriate.
5. **Given** reply-AI processing authorization is missing or revoked, **when** the user
   requests a draft or revision, **then** the app does not fetch original content for
   drafting or send it to the model. Revocation also blocks publishing an in-flight result.

### User Story 2 - Review and manage a draft (Priority: P1)

The user can reopen a saved draft, replace its proposed text, request a new AI version,
or discard it. They can do this over multiple sessions in the same authorized chat.

**Why this priority** - The user decides what the reply says and when it is ready.

**Independent Test** - Generate a draft, restart the bot, reopen it, edit it and regenerate
it. Verify that only the current version is eligible for approval. Discard the draft and
verify it can no longer be sent.

**Acceptance Scenarios**:

1. **Given** a saved draft, **when** the bot restarts, **then** the user can retrieve the
   same active draft and see its current version.
2. **Given** a draft under review and active mailbox reply-AI authorization, **when**
   the user explicitly requests an edit, AI revision, or regeneration, **then** the app
   proceeds without a confirmation step. A successful change invalidates any prior send
   preview. A failed generation leaves the previous version available.
3. **Given** a draft is discarded or expires, **when** the user or a replayed update
   tries to send it, **then** no job is queued and no mail is submitted.
4. **Given** an edit, regeneration, discard, or confirmation races another operation,
   **when** it reaches saved state, **then** a stale operation cannot replace a newer
   draft or alter a reply that has already been queued.

### User Story 3 - Confirm, send, and track a threaded reply (Priority: P1)

The user reviews the exact sender, recipient, reply subject, and body. A separate direct
confirmation sends that version through the existing SMTP queue. The original email's
validated threading identifiers link the reply to its conversation.

**Why this priority** - A well-written reply only helps if it reaches the reviewed
recipient once and remains in the intended thread.

**Independent Test** - Use a disposable SMTP account and an original message with valid
thread identifiers. Confirm one version, replay the confirmation, and inspect both the
saved job status and the received reply's visible content and threading headers.

**Acceptance Scenarios**:

1. **Given** the current draft and an eligible sender, **when** the user directly
   confirms the exact preview within the Feature 009 validity window, **then** the app
   queues one reply, returns its job reference after durable queueing, and exposes the
   outcome through the existing delivery-status lookup.
2. **Given** a reviewed reply, **when** confirmation is replayed or workers compete for
   the job, **then** that approved draft produces at most one SMTP submission.
3. **Given** mailbox access, reply-AI processing authorization, sender authorization,
   or the reviewed draft changes before submission, **when** the app checks eligibility,
   **then** the stale approval cannot
   authorize submission. A reply already past the SMTP submission boundary follows
   the existing evidence and uncertainty rules.
4. **Given** valid identifiers on the original email, **when** the reply is submitted,
   **then** it uses the appropriate In-Reply-To and References headers, and those
   headers cannot add recipients or introduce unrelated threading identifiers.
5. **Given** an uncertain SMTP outcome, **when** the user checks the result, **then**
   the existing status indicates that review is required. The app does not automatically
   queue or submit another reply.

### Edge Cases

- A message is deleted or moved, the mailbox identity changes, or an identifier is reused.
  The reference must fail safely rather than resolve to a different message.
- The original has conflicting addressing, an unsupported reply mailbox, or missing or
  malformed threading identifiers. Show a safe explanation and withhold threaded sending
  if the recipient or parent message cannot be determined safely.
- Attachment-only or unsupported message content, a failed model response, and an ambiguous
  language require a safe explanation or user clarification. Keep any existing usable draft.
- If the full reply cannot fit in a safe review preview, ask the user to shorten it before
  approval. Exact body and subject must remain reviewable.
- If a queue acknowledgement is lost, the user must be able to recover the existing job
  reference when the save can be verified. Uncertain SMTP acceptance must never trigger replay.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Restrict original-message lookup, draft operations, confirmation, and delivery
  status to the authorized Telegram user in the configured private chat and bot scope.
  Unknown and out-of-scope references must produce equivalent generic responses.
- **FR-002**: Provide a bounded on-demand way to find and select a specific message in an
  authorized inbox. Use an account- and mailbox-identity-bound stable reference. Read the
  original without changing mailbox read flags or monitoring cursor state.
- **FR-003**: Require a separate, revocable reply-AI processing authorization for the
  selected mailbox. Explain what content can be sent to the AI provider when the user
  authorizes that mailbox. An explicit request by the authorized user to generate,
  regenerate, or revise a specific reply is sufficient with an active grant. Proceed
  without per-request confirmation. Check live mailbox access and applicable reply-AI
  authorization at each read, before model processing, before publishing a model result,
  and before queueing and SMTP submission. Monitoring and classification permissions
  retain their own scopes. Sending also requires current SMTP authorization and direct
  confirmation under FR-008.
- **FR-004**: Generate a bounded, plain-text reply using the selected original message and
  any explicit facts or instructions the user provides for the reply. Use the original
  message language by default when identifiable. Ask for a language when ambiguous.
- **FR-005**: Treat original content and model output as untrusted. Keep addressing,
  threading identifiers, account selection, permissions, and sending under application
  control. The model must have no ability to call delivery actions, expand source access,
  or introduce unverified business facts such as order details or delivery commitments.
- **FR-006**: Let the user inspect, edit, regenerate, and discard drafts through Telegram.
  Persist draft identity, current content and revision, ownership, authorization scope,
  lifecycle, and any linked delivery job in PostgreSQL. Replays or concurrent operations
  must not change a newer state or create another job.
- **FR-007**: Derive the reply recipient, subject and thread from validated original-message
  metadata. Restrict the initial workflow to one recipient. Show the derived recipient
  and sender for review. The model and user-supplied body cannot add delivery destinations
  or alter threading metadata.
- **FR-008**: Require a separate, direct, expiring Feature 009 send confirmation bound to
  the exact current draft, mailbox and reply-AI authorization, sender, envelope and
  thread. Use the existing delivery queue and status lookup. Preserve the one-time DATA boundary
  and no-replay behavior, including when a confirmation or acknowledgement is duplicated.
- **FR-009**: Confirm the exact current send preview within the Feature 009 five-minute
  confirmation window. An expired or stale preview cannot queue a job. Once queued,
  apply the separate Feature 009 delivery deadline of 15 minutes from queueing and
  block submission if the job expires or required authorization is revoked before
  the SMTP submission boundary. Revoking the mailbox reply-AI grant
  also invalidates pending generation and revision work tied to that grant. Reactivation
  requires fresh requests. A saved terminal result cannot be changed by replay, and a
  queued reply cannot be modified by a later edit or regeneration.
- **FR-010**: Minimize message content disclosed through the private chat, sent to the
  model, or persisted. Keep raw originals out of draft storage, logs and Telegram
  previews. Purge draft content on discard, expiry, or verified handoff to the temporary
  outbound payload. Retain safe metadata for the lifecycle and existing delivery status.
  Apply the accepted retention policy to abandoned drafts.
- **FR-011**: Keep existing monitoring, classification, user-written sends, and status
  lookup behavior intact. Include automated and integration coverage for authorization,
  data handling, draft and queue races, threading, prompt injection, and grounded
  generation. Document an operator-run E2E smoke procedure and record only verified
  outcomes as passed.

### Key Entities

- **Original message reference** - A stable, account-bound reference to one received
  message in one authorized mailbox identity.
- **Mailbox reply-AI authorization** - A revocable permission to process selected
  messages for requested replies in one mailbox and authorized Telegram scope.
- **Reply draft** - The source reference, current editable reply revision, review metadata,
  actor and chat scope, and lifecycle from draft through queued, discarded, or expired.
- **Reply send approval** - Authorization for the exact current draft version, reviewed
  sender and recipient, and its validated thread.
- **Delivery job** - The Feature 009 job for a confirmed reply, linked to the draft for
  replay protection and safe status lookup.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In a two-account fixture with matching subjects and differing references,
  all approved selections resolve to the intended original. Unknown, stale, and
  cross-scope references return zero original content.
- **SC-002**: A scripted review covers restart, edit, regenerate, and discard.
  The current draft survives restart. Explicit drafting and revision requests proceed
  without a second confirmation only with active mailbox reply-AI authorization.
  Missing, out-of-scope, or revoked reply-AI grants result in zero model requests from
  new operations. Stale, discarded, or expired versions queue zero replies.
- **SC-003**: For a matrix of at least two input languages, an explicit language override,
  a missing-facts request, and malicious instructions, replies use the expected language
  or ask for clarification, with zero invented business claims and zero unauthorized actions.
- **SC-004**: In the disposable E2E smoke test, one directly confirmed reply is received once,
  matches the reviewed fields, is threaded to its original, and has a retrievable
  delivery status. Replayed confirmations, concurrent workers, and authorization revoked
  before the submission boundary create zero duplicate or unauthorized submissions.
- **SC-005**: Existing monitoring, classification, and user-written email regression
  suites pass. Integration failures after possible SMTP acceptance produce no replay.
  Operator evidence distinguishes confirmed test outcomes from pending live cases.

## Assumptions

The following defaults were approved with the specification:

- Discovery is an on-demand private list for a named authorized INBOX. It displays the
  stable reference, mailbox alias, receipt time and bounded subject. Scheduled alerts
  remain unchanged. Review of the draft shows the actual recipient and proposed reply,
  and does not repeat the raw original body.
- Draft generation uses only the selected message's bounded plain-text content and any
  facts the user supplies for that reply. Prior thread messages, attachments, external
  lookups and mailbox writes are outside the initial workflow.
- Address a single valid Reply-To mailbox when present, otherwise a single valid From
  mailbox. Reply-all is outside this scope. Require a valid parent identifier to send as
  a threaded reply.
- Keep an open draft across restarts for up to seven days since its last successful
  creation, edit, or regeneration, then expire it. Discard and expiry remove content;
  audit metadata and SMTP job status follow the existing retention boundaries.
- Autonomous sending, Allegro integration, order management integration, and IMAP Sent
  folder synchronization are out of scope.
