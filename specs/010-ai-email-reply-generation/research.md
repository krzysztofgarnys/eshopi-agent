# Research and design decisions - AI Email Reply Generation

## Mailbox references and discovery

**Decision.** Use an opaque random reference in PostgreSQL, scoped to actor, chat, bot,
account generation, active INBOX grant, UIDVALIDITY and UID. Use verified IMAP TLS,
read-only EXAMINE and bounded UID FETCH with BODY.PEEK for required header/body parts.
Capture INTERNALDATE for display and allow small sparse windows rather than assuming
UIDs are consecutive. Recheck namespace and requested UID when fetching the original.

**Rationale.** The IMAP identity is mailbox name, UIDVALIDITY and UID. A subject,
Message-ID, message sequence number or UID alone cannot safely identify the original.
The current discovery and content workloads already enforce TLS and subprocess deadlines.
Scheduled count and classification alerts continue unchanged. [RFC 9051, UID identity](https://www.rfc-editor.org/rfc/rfc9051.html#section-2.3.1.1)

**Alternative considered.** Attach reply references to every scheduled alert or query
IMAP from the Bot. The former changes an existing alert's privacy contract. The latter
requires broader Bot privileges and protected credentials it currently cannot read.

## Mailbox reply-AI authorization and asynchronous operations

**Decision.** Reuse the current active READ_AND_NOTIFY or CLASSIFY_AND_NOTIFY grant as
the mailbox-access boundary. Manage a separate, revocable reply-AI grant in the same
mailbox and Telegram scope. Use explicit on-demand commands for discovery and direct
generation or AI revision requests. Process them through one bounded PostgreSQL lane.
Users retrieve safe results on demand in the same scope. Reuse existing mutation receipts
for completed local draft actions and operation enqueue so retries cannot dispatch twice.

**Rationale.** Monitoring grants establish which inbox can be accessed. The reply-AI
grant records the mailbox's processing policy. Each direct request identifies the
particular message or draft to process. Process separation preserves the role grants and
lets requests survive restarts. Lookups avoid an additional proactive delivery channel.

**Alternative considered.** Require signed consent for every generation or revision.
The revised design uses a mailbox policy with an explicit request for
each message or draft. Direct confirmation still applies to sending.

## Grounding and language

**Decision.** Use a no-tool Responses adapter with strict parsed output, no conversation
chaining and `store=False`. The draft choice is a language, a bounded sequence of allowed
phrase IDs, and optional IDs of facts explicitly supplied by the user. Source text can
guide what to ask. Only the renderer's approved phrases and exact validated user facts
can become automated draft text. Support English and Polish initially. When safe
phrasing is unavailable, request an override or user-written text.

**Rationale.** Schema validation controls shape and cannot establish the truth of
arbitrary generated prose. The finite renderer prevents the model from asserting a
delivery date, promise or order state. Literal user edits remain subject to exact
send review. Handle provider refusals and incomplete outputs explicitly.
[Structured Outputs guide](https://developers.openai.com/api/docs/guides/structured-outputs)

**Alternative considered.** Accept free-form drafts on the instruction to avoid
hallucinations or use a second model as verifier. Neither supplies a deterministic
boundary for invented business facts.

## Recovery, revocation and locks

**Decision.** Use claim tokens and PostgreSQL deadlines for mailbox operations. Allow
pre-dispatch lookup/read recovery while the request is valid. Fence the one model
dispatch before calling the provider, so unresolved dispatch becomes a safe failed
operation that requires a new explicit request under active authorization to retry.
Lock task, monitor grant and account in that order. Serialize live reply-AI grant checks
and policy writes on the account lock before locking an operation, draft or outbound job.
Bind work to its original grant ID so reauthorization
does not revive work blocked by revocation. Keep immutable scope snapshots so monitor
grants can be deleted independently of historical drafts or jobs.

**Rationale.** Recurring task changes lock task and grant before account. Acquiring
those rows after account risks deadlock with pause/delete/resume. Using the same order
makes the pre-effect checks serialize with revocation. A committed permit or dispatched
provider call cannot be undone. Fence later results and preserve truthful outcomes.

**Alternative considered.** Recheck grants with unlocked reads and assume every current
or future hold writer serializes on the account row. The explicit shared order avoids
that dependency on undocumented writer behavior.

## Preserve the existing queue and build threads locally

**Decision.** Store only validated typed threading metadata in the draft and temporary
outbound payload. In-Reply-To uses the verified parent's Message-ID. References uses
the bounded valid parent chain plus the parent ID, with one validated parent
In-Reply-To usable when References is absent. Reject malformed or duplicate mandatory
addressing/parent fields, preserve the parent when trimming a valid chain, and keep
provider-specific headers out. Use a unique nullable draft link in the existing
outbound job table and a shared queue insertion transaction.
[RFC 5322, destination addresses](https://www.rfc-editor.org/rfc/rfc5322.html#section-3.6.2) · [RFC 5322, identification fields](https://www.rfc-editor.org/rfc/rfc5322.html#section-3.6.4)

**Rationale.** A stable draft link deduplicates sends beyond Telegram update replay.
The existing queue already fences DATA, records uncertainty and exposes scoped status.
A closed set of revalidated header fields prevents content or model output from
injecting headers and maintains the existing approval boundary.

**Alternative considered.** Open a separate reply queue or accept arbitrary original
thread fields through the model. The first would duplicate delivery safety. The second
would let untrusted data change the approved envelope or thread.
