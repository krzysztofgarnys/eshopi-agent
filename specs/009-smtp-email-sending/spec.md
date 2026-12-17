# Feature Specification: SMTP Email Sending

**Feature Branch**: `009-smtp-email-sending`

**Created**: 2026-12-17

**Status**: Approved with Telegram delivery-status lookup and explicit shared credential replacement

**Input**: Send a one-time email through an existing account after the authorized Telegram user confirms its exact contents and destination.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Send a user-written email from Telegram (Priority: P1)

The authorized user chooses an existing SMTP-enabled account and supplies the recipients,
subject, and exact plain-text body. The bot shows the complete message and asks the user
to confirm. The worker submits the confirmed message independently of Telegram polling.
The bot acknowledges durable queueing and provides a reference for checking the outcome.

**Why this priority**: Sending a user-approved message is the core capability.

**Independent Test**: Using a disposable sender and recipient, request a send with a
multi-line body. Check that nothing is submitted before confirmation, then compare the
received message with the preview and inspect the recorded submission result.

**Acceptance Scenarios**:

1. **Given** a usable sender and complete request, **when** the authorized user asks
   to send it, **then** the preview shows the resolved account alias and From address,
   every recipient, the full subject, and the exact body, including line breaks.
2. **Given** a valid preview, **when** the same user replies directly with `/confirm`
   in the same private chat within five minutes, **then** one authorized job is saved
   and the bot reports it as queued only after the save is verified.
3. **Given** an unauthorized sender, ambiguous account, missing fields, modified preview,
   expired confirmation, or forwarded request, **when** sending is requested or confirmed,
   **then** no message is submitted. The authorized user can correct the details and
   request a fresh preview.
4. **Given** a quoted instruction or pasted message content, **when** it contains action
   language, **then** that content cannot change the approved recipients, message,
   or sender or initiate a separate action.

### User Story 2 - Configure and verify SMTP without exposing credentials (Priority: P1)

The Credential Operator optionally enables SMTP on an existing account using a trusted
submission endpoint and a configured From address. The operator can use the same login
and password as IMAP or supply SMTP-specific credentials. Verification authenticates
over the configured encrypted connection and sends no email.

**Why this priority**: A reliable sender needs an explicit credential and endpoint
boundary before the worker can submit mail.

**Independent Test**: Prepare two existing test accounts, one with shared credentials
and one with separate credentials. Verify the supported TLS modes and confirm that
both existing IMAP monitors continue operating.

**Acceptance Scenarios**:

1. **Given** an existing account and valid SMTP settings, **when** the operator verifies
   implicit TLS or mandatory STARTTLS, **then** the result indicates whether secure SMTP
   authentication succeeded, without submitting a message or returning raw server text.
2. **Given** an untrusted, expired, or hostname-mismatched certificate or a failed or
   unavailable STARTTLS upgrade, **when** verification or delivery is attempted, **then**
   authentication and message transmission are blocked.
3. **Given** a shared or separate credential set, **when** it is used or replaced, **then**
   usage is authorized for the exact protocol, account and endpoint. Existing IMAP
   access and its stored monitoring progress are preserved.
4. **Given** an account with no SMTP settings, **when** the feature is introduced,
   **then** it remains usable for its existing IMAP workflows and cannot send email.
5. **Given** a shared account, **when** the operator invokes an independent password
   replacement command, **then** the command directs them to `replace-shared-password`
   without writing either credential. An explicit shared replacement updates both bindings
   and the SMTP profile revision in one transaction only after both endpoints authenticate.
6. **Given** an account with separate credentials, **when** the operator replaces one
   password, **then** the other protocol's credential remains usable and unchanged.

### User Story 3 - Recover interrupted sends and inspect outcomes (Priority: P1)

The authorized user can check a confirmed send's status from Telegram using its job
reference. The operator can correlate the same reference with durable attempt history.
Restarting workers or replaying Telegram updates does not create another submission
for the same approved operation. A potentially accepted submission requires review.

**Why this priority**: An unclear response from the mail server can otherwise result in
the same email being sent twice.

**Independent Test**: Use a controllable SMTP test service to interrupt a job before
submission, reject a recipient, and withhold the final acknowledgement after receiving
a message. Restart competing workers and inspect their accepted-message counts and
recorded outcomes.

**Acceptance Scenarios**:

1. **Given** one confirmed job and simultaneous workers or replayed confirmations,
   **when** execution progresses, **then** at most one worker crosses the submission
   boundary for that operation.
2. **Given** an interruption before any possible submission, **when** the worker
   restarts, **then** it can recover the same authorized job within its validity window.
3. **Given** a loss of acknowledgement after acceptance became possible, **when**
   processing recovers, **then** the operator sees an uncertain outcome requiring review,
   and no worker automatically resubmits that job.
4. **Given** several recipients and one rejected before message transfer, **when**
   submission is attempted, **then** the worker aborts before sending the message to
   the server and records a definitive failure for the request as a whole.
5. **Given** an accepted message, **when** the worker records the positive final
   response, **then** the outcome reads "accepted by the SMTP server." It does not
   assert mailbox delivery, receipt, or reading.
6. **Given** a queued or settled job reference, **when** its authorized user requests
   its status in the originating private Telegram chat, **then** the bot reports the
   saved outcome without confirmation or writes. A reference belonging to another
   scope is indistinguishable from an unknown reference.

### Edge Cases

- A changed sender profile, bound credential, or From address, or a disabled account
  or SMTP profile invalidates approvals for that profile before submission. A call
  already past the submission boundary must be recorded according to the evidence.
- A lost Telegram acknowledgement after approval may leave the user unsure whether a
  job was queued. The original approval remains replay-safe and resolves to at most
  one durable job. A fresh request requires fresh review and confirmation.
- An unclear job save must not be reported as queued. A failed or uncertain send must
  not be reported as accepted.
- Duplicate or invalid recipients, unsupported address forms, header controls, and
  payloads that cannot fit a complete review preview require correction before queueing.
- A newly approved message with identical content can be intentional. Duplicate
  suppression applies to the same approval, not to independent, explicitly approved sends.
- Correct TLS and authentication alone do not prove the configured From address or a
  given recipient will be accepted by the provider for a particular message.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: An existing account MUST support optional SMTP configuration with one
  operator-approved From address. Accounts without SMTP MUST keep their current IMAP
  behavior. Account disable MUST prevent new SMTP submissions.
- **FR-002**: The Credential Operator MUST be able to configure, verify, replace and
  disable SMTP settings using protected operator inputs. Verification MUST report safe
  connection and authentication outcomes without submitting mail.
- **FR-003**: The Credential Store MUST support shared or separate IMAP and SMTP
  credentials while keeping encrypted passwords bound to their protocol, account,
  endpoint, and applicable credential revision. Shared mode MUST explicitly authorize use
  at both endpoints. Neither protocol may decrypt or apply a credential under the other
  protocol's binding. A failed shared credential update MUST leave the previous
  stored configuration and credential bindings intact. The Credential Operator MUST use
  an explicit shared replacement command. The existing IMAP replacement command MUST
  direct the operator to that command without modifying either binding. The shared
  command MUST validate the replacement against both endpoints before atomically updating
  both bindings. Separate credentials MUST remain independently replaceable.
- **FR-004**: SMTP MUST support operator-selected implicit TLS and mandatory STARTTLS.
  Both MUST validate the certificate chain and configured server hostname before
  authentication or message transfer. Plaintext fallback and certificate overrides
  MUST be unavailable.
- **FR-005**: The `send_email` tool MUST propose one send per request using information
  supplied by the user. The model MUST have no ability to choose an unconfigured endpoint,
  obtain credentials, perform a send, or infer missing message content or recipients.
- **FR-006**: The application MUST require direct, expiring confirmation scoped to the
  authorized user, private chat, bot, original request, exact sender configuration,
  recipients, subject, and body. Every transmitted recipient and the entire plain-text
  content MUST be reviewable before confirmation. Mutations to the approved values
  require a fresh preview.
- **FR-007**: A valid approval MUST produce a single durable one-time job for execution
  by the worker. The worker MUST recheck the account and exact approved sender
  configuration before any submission. Only explicit authorization for that job permits
  delivery. The worker MUST operate without model access and while Telegram polling is
  stopped.
- **FR-008**: Durable state MUST prevent replay and concurrent submission of the same
  approved job. Recovery MUST distinguish pre-submission work from a possibly submitted
  request and MUST never automatically retry an uncertain SMTP submission.
- **FR-009**: The worker MUST persist lifecycle status and attempt history with a
  correlation reference, timestamps, and safe outcome codes. At minimum distinguish
  queued, in progress, accepted by SMTP, definitively failed, expired or revoked, and
  uncertain. Operator inspection MUST be available without exposing message contents
  or authentication details. SMTP acceptance has the meaning described in
  [RFC 5321](https://www.rfc-editor.org/rfc/rfc5321.html#section-6.1).
- **FR-010**: Rejecting any of the approved recipients before message transfer MUST
  abort the entire submission attempt. Only the exact approved From address and
  recipients may appear in the envelope or corresponding message headers.
- **FR-011**: IMAP or SMTP usernames, passwords, ciphertext, and encryption keys MUST
  remain inaccessible to Telegram, model contexts, and logs. The bot may read only
  the sender metadata needed for confirmation and queueing. Delivery history MUST omit
  full recipient addresses, subjects, bodies, and raw SMTP responses. Store approved
  content only while needed to submit the durable job.
- **FR-012**: The outbound submission boundary MUST support requests from future
  approved business flows without allowing those flows to bypass consent. Existing
  scheduled reminder, IMAP monitoring, and classification workflows MUST retain
  their behavior. The feature MUST include unit, PostgreSQL integration, security,
  and documented live smoke tests.
- **FR-013**: The authorized user MUST be able to check one send by its job reference
  through a read-only Telegram operation. Lookups MUST enforce the original user, chat,
  and bot scope and return only the saved status, safe reason, and relevant timestamps.
  Status reads MUST require no confirmation, write no state, and disclose no message
  content or credentials.

### Key Entities *(include if feature involves data)*

- **SMTP sender profile** associates an existing email account with a trusted endpoint,
  TLS mode, configured From address, credential mode, and current authorization identity.
- **Endpoint-bound credential** authorizes a particular account and protocol endpoint.
  In shared mode, the same operator-approved login and password can serve two
  independently bound endpoints.
- **Approved email submission** records one exact reviewed message, requester and chat scope,
  sender authorization identity, validity window, and current outcome.
- **Submission attempt** records execution timing, the approved job reference, the
  submission outcome, and a safe failure or uncertainty reason.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In a live smoke test for each TLS mode, one confirmed request reaches the
  test inbox once, matches all reviewed fields, and has one accepted outcome. Setup
  verification and unconfirmed requests produce zero messages.
- **SC-002**: Across the credential-mode and negative TLS test matrix, shared and
  separate credentials authenticate only at authorized endpoints. All invalid TLS,
  wrong binding, and unauthorized access cases produce zero credential disclosures and
  zero submitted messages.
- **SC-003**: Replayed approvals and concurrent workers produce at most one accepted
  submission for each confirmed request. A simulated lost final acknowledgement
  produces one durable uncertain outcome and zero automatic repeat submissions.
- **SC-004**: Interruptions before possible submission allow an eligible job to resume.
  A stale or expired approval and a rejected recipient produce zero message transfers.
- **SC-005**: The existing reminder, IMAP, credential, and classification regression
  suites pass. Tests and live smoke evidence record whether each expected outcome
  occurred, with unverified live checks kept pending.
- **SC-006**: The authorized private chat can look up queued, accepted, and uncertain
  requests with zero confirmations and zero writes. Every cross-scope or unknown
  reference returns the same generic lookup result.

## Assumptions

- The initial release is manual, one-time, plain-text sending. It supports one to five
  explicit To recipients and a complete preview that fits in one Telegram message.
  CC, BCC, groups expanded by the application, HTML, attachments, AI-written replies,
  reply threading, automated or scheduled sending, bulk sending, and OAuth are outside
  this feature.
- The user provides the body verbatim. Normal transport encoding and line-ending
  representation preserve the reviewed text. A request to compose or paraphrase
  a message requires the user to provide the final wording before preview.
- A queued job is eligible to start for 15 minutes after confirmation. A worker can
  reclaim unstarted work in that window. Once a submission attempt *may* have crossed
  the provider boundary, loss of confirmation requires review. This first release
  performs no automatic new attempt after a definitive failed submission either.
- A sender profile or credential change requires fresh confirmation for queued work.
  In shared mode a deliberate replacement applies to both configured endpoints while
  preserving their separate bindings. Existing IMAP-only accounts require no change.
- The approved recipient addresses, subject, and body are removed from the live job
  record after terminal settlement or expiry. Minimal audit metadata remains. The
  Telegram preview, external mail systems, and backups have separate retention.
- The bot acknowledges queueing with the job reference used for Telegram status lookup
  and operator inspection. Proactive result notifications, recipient delivery tracking,
  and a general-purpose outbox UI are outside this feature.
- SMTP endpoint verification uses a test connection with no submission.
  [RFC 8314](https://www.rfc-editor.org/rfc/rfc8314.html#section-3.3) describes the
  supported TLS modes.
