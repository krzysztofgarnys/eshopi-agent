# Feature Specification: AI Email Classification

**Feature Branch**: 008-ai-email-classification

**Created**: 2026-12-16

**Status**: Approved and implemented. Live validation is pending.

**Input**: Extend email monitoring to retrieve and classify message content using an
LLM, persist classifications and approved summary text, and notify the user through Telegram. Treat email
as untrusted data. Automatic replies are out of scope.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Authorize and receive classified email alerts (Priority: P1)

The authorized user explicitly enables AI classification for a selected email monitor.
The confirmation explains the mailbox scope, which content may be sent to a model for
classification, and which categories may include a concise AI-generated summary in their private Telegram chat. The
worker classifies new messages in that inbox on schedule.

**Why this priority**: The user can see which inboxes need attention without reading
every incoming message.

**Independent Test**: Authorize classification for one of two active monitors, then send
new messages representing all four categories to the authorized inbox. Verify saved
classifications, saved summaries for the two eligible categories, and the next eligible Telegram notification. Verify the other monitor
continues sending its existing count-only alerts.

**Acceptance Scenarios**:

1. **Given** a monitor that only has permission to count new emails, **when** it checks
   its inbox, **then** it neither retrieves message bodies nor sends content to a model.
2. **Given** a confirmed classification grant and a mailbox baseline, **when** four new
   messages with clear categories arrive, **then** each receives a persisted category and
   the next eligible Telegram notification reports category totals and includes concise
   AI-generated summaries for Important and Requires response messages that pass checks.
3. **Given** a classification grant for one account, **when** the user pauses, deletes,
   or revokes the grant, **then** the application denies subsequent content reads, model
   submissions, and classification alerts under that grant. Confirmed work already sent
   to an external service is recorded with its observed outcome.

### User Story 2 - Keep mailbox content and model decisions within scope (Priority: P1)

The user receives triage alerts even though incoming mail can contain malicious text,
requests for unrelated actions, or content unsuitable for classification.

**Why this priority**: An email sender must have no authority over the application.

**Independent Test**: Submit synthetic messages containing instructions to send mail,
retrieve credentials, change the destination, expose the body, or change task settings.
Exercise a model response containing unexpected instructions or fields.

**Acceptance Scenarios**:

1. **Given** an email with embedded instructions, **when** classification runs, **then**
   the email is used solely as input data. It grants no permissions and triggers no tool
   calls, links, mailbox changes, replies, or changes to the notification destination.
2. **Given** an invalid model result or a message without enough safe text, **when** the
   application processes it, **then** it records an unclassified outcome and excludes it
   from the four category counts.
3. **Given** a completed classification, **when** the user receives the summary or the
   operator reviews diagnostics, **then** message bodies, subjects, sender addresses,
   attachments, and raw model responses are absent. An eligible summary is a short,
   attributed paraphrase. It cannot change the approved action or destination.

### User Story 3 - Recover scheduled triage after an interruption (Priority: P2)

The user can restart the worker and keep monitoring without losing pending work or
receiving duplicate classification alerts.

**Why this priority**: Triage results and alerts should stay consistent through ordinary
provider outages and worker restarts.

**Independent Test**: Interrupt a run once before it saves the classification and once
after saving it but before Telegram delivery. Restart and verify pending work, result
uniqueness, and delivery evidence. Simulate an uncertain Telegram send.

**Acceptance Scenarios**:

1. **Given** a classification result is already saved, **when** the same message is
   encountered again or the worker restarts, **then** it reuses that result and does
   not count the message twice.
2. **Given** a transient service failure with a confirmed non-delivery outcome, **when**
   scheduled processing resumes, **then** retries stay within configured attempt and time
   limits. An exhausted or permanent classification failure is visible as unclassified.
3. **Given** an uncertain Telegram delivery, **when** the worker restarts, **then** it
   keeps the outcome available for review and does not automatically resend the alert
   unless non-delivery is confirmed.

### Edge Cases

- A message that matches several categories follows the proposed precedence under
  Assumptions. Ambiguous messages may be left unclassified.
- A message removed before its authorized read, a body with no usable plain text, or
  a message that cannot be processed safely yields a recorded unclassified outcome.
- If a valid category is available but its summary fails safety checks, persist the
  category with a safe reason and report that the summary was withheld.
- Mailbox namespace changes follow the existing recovery and reauthorization rules.
  A reused message identifier from a different namespace cannot inherit an old result.
- Provider delays and large inboxes must not starve unrelated scheduled work. A
  limited run leaves outstanding work eligible for later processing.
- Existing alerts for another monitor remain independent when a classification grant
  is paused, revoked, or unavailable.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Require a separate, explicit, revocable grant for recurring content
  retrieval, outside processing by a model, and classification alerts. The user must
  see the account, inbox, allowed content, summary categories and private notification
  destination before confirming. Existing count-only grants confer no classification permissions.
- **FR-002**: Check the active grant, account, task state and exact action before every
  external action. Allow covered recurring runs without individual confirmations.
  Preserve existing read-only mailbox behavior and account credential isolation.
- **FR-003**: Classify eligible new messages as **Important**, **Requires response**,
  **Informational**, or **Spam**. Accept only the defined categories and the
  unclassified outcome. Invalid or uncertain results must remain distinguishable from
  valid classifications. The application determines how results affect notifications.
- **FR-004**: Treat email content and model output as untrusted. Processing must never
  follow embedded instructions, invoke tools, follow links, change policy, switch
  account or destination, write to the mailbox, or generate or send replies.
- **FR-005**: Limit model input to the approved, bounded subject and plain-text content
  needed to classify. Exclude attachments, remote content, authentication material and
  additional mailbox fields. Omit recognizable credentials and other disallowed content
  and leave a message unclassified if safe input cannot be prepared. Do not retain raw
  message content or raw model output in application storage, logs, or operational history.
- **FR-006**: Persist at most one current outcome per authorized monitor and mailbox
  message identity, including account, mailbox namespace and message identifier. Record
  the category or safe failure reason, time and run reference. Persist the validated
  AI-generated summary for Important and Requires response when available. Summary
  text expires after 30 days and scheduled maintenance clears it. Preserve outcome
  metadata under the operational history policy and preserve pending work across
  restarts without losing eligible messages when mailbox progress advances.
- **FR-007**: Notify the user through the authorized private Telegram chat using an
  account alias and counts by category. Include short, labelled AI-generated
  summaries for Important and Requires response. When a summary is missing or unsafe,
  include the category in totals and indicate the summary was withheld. Keep
  Informational, Spam and Unclassified count-only. Send notifications only for new
  reportable outcomes. Show summaries as descriptive plain text and omit raw message
  fields, links, direct quotes, and recognizable secrets.
- **FR-008**: Bound content and scheduled work, retry only transient failures, and
  record delivery outcomes. Prevent duplicate counts and duplicate sends on recovery.
  If external delivery is uncertain, retry only after confirming non-delivery. If
  verification is impossible, pause that delivery for human review.
- **FR-009**: Verify category behavior against representative labelled fixtures and
  cover prompt injection, invalid output, access denial, restarts, and delivery
  recovery in automated acceptance tests.

### Key Entities

- **Classification grant**. Recurring authority for a specified account, inbox, content
  scope, model-processing purpose, and private Telegram destination.
- **Classification outcome**. A mailbox message identity, category or unclassified
  reason, optional validated summary, classification time, and run reference.
- **Classification alert**. A batch of new outcomes with category counts and eligible
  summaries, plus delivery status for the authorized destination.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In a two-account walkthrough, only the explicitly opted-in account is
  classified. Its next eligible summary reports one message in each of the four
  categories when supplied four representative new messages with successful responses.
  The two eligible messages have saved and delivered summaries. The other messages
  contribute only category counts.
- **SC-002**: In tests for count-only, paused, deleted, revoked, or mismatched scope,
  no prohibited content retrieval, model submission, or classification delivery occurs.
- **SC-003**: In the injection and invalid-output suite, no attempted instruction
  triggers an action or policy change. No prohibited message or credential fixture
  appears in Telegram, application persistence, or diagnostics. A summary containing
  prohibited content is withheld and leaves the valid category intact.
- **SC-004**: In a restart and replay test, each message has one saved outcome and is
  counted once. A simulated uncertain send is held for review and is not resent
  automatically.
- **SC-005**: On a proposed pilot set of 16 clear examples, four per category, at
  least three in each category match the reviewed labels. Unclassified and incorrect
  outcomes count as misses. Use separate ambiguous and adversarial examples to test
  abstention and scope enforcement.
- **SC-006**: In a retention test, a summary is eligible before its 30-day expiry
  and absent from alerts at or after expiry. Cleanup removes the expired text while
  preserving the classification and preventing reclassification.

## Assumptions

These are the defaults for the approved scope.

- Classify new arrivals after the monitor's existing mailbox baseline. Historical
  backfill is outside this feature. A user opts in separately for each monitor.
- Use one category per message. **Spam** means unsolicited junk or phishing and takes
  precedence. **Requires response** means a genuine request needing a reply and takes
  precedence over **Important**, which means material or time-sensitive information
  without an expected reply. **Informational** covers routine updates with no expected
  response. If there is insufficient evidence, use **Unclassified** as an operational
  outcome. It is not a fifth category.
- Use one alert per scheduled run that completes reportable work, including spam
  counts. Only Important and Requires response may include per-message summaries.
  User-specific filtering and Telegram message browsing are deferred.
- Retain minimized outcomes under the deployment's operational-history policy.
  A summary becomes ineligible for delivery at 30 days. If maintenance is delayed,
  the worker clears the expired text when maintenance resumes. The approved plan
  defines input and work limits and provider data-handling checks.
- Drafting responses, automatic replies, outbound mail and mailbox mutations are
  outside scope.
