# Implementation Plan - AI Email Reply Generation

**Branch** `010-ai-email-reply-generation` | **Date** 2026-12-18 | **Specification** [spec.md](spec.md)

**Review status** - The user approved the revised specification and implementation plan for task generation.

## Summary

The authorized user discovers an original message in a named INBOX, explicitly requests
a draft under the active mailbox reply-AI grant, and reviews a durable editable reply
in their private Telegram chat. Requests to generate or revise proceed directly.
A separate Feature 009 confirmation atomically hands off the current draft to the
existing outbound queue. The worker checks applicable source, reply-AI and sender authorization before
external work and before the existing one-time DATA permit.

## Technical Context

| Area | Decision |
|---|---|
| Runtime | Python 3.13, the Telegram Bot, independent Worker and protected Windows launcher on existing deployment platforms. |
| Dependencies | Reuse SQLAlchemy, Alembic, Pydantic, the OpenAI Responses SDK, and the standard-library IMAP, MIME and SMTP adapters. Add no new dependency or service. |
| Storage | Add scoped reply-AI grants, mailbox operations, opaque message references, and a draft lifecycle with a separate expiring payload in PostgreSQL. Reuse mutation receipts, outbound records and delivery status. |
| Control | The Bot interprets literal reply commands, confirms and renders results. Only the Worker reads IMAP, invokes the drafting provider, or submits SMTP. |
| Bounds | At most 10 results from a recent window of 256 UIDs per lookup and one new reply operation per Worker iteration. Use the existing IMAP and model deadlines, five minutes of operation eligibility and a 45-second claim. Exclude raw original text from storage. Preserve Feature 009 preview, queue and SMTP timing limits. |
| Scope | One configured private actor/chat/bot, INBOX, one validated reply recipient, and one active draft for each scoped source. Explicit send approval applies to one current revision. |
| Testing | Locked pytest, disposable PostgreSQL restricted-role and race tests, isolated IMAP/model/SMTP fixtures, and a separate live E2E walkthrough. |

## Constitution Check

| Principle | Design and verification |
|---|---|
| I-II | Build one purpose-limited reply workflow in the existing Bot and Worker. Share queue insertion, account locking and credential verification. Keep the drafting contract distinct from classification. |
| III, IX-X | Record the approved behavior in the spec. Gate tasks and implementation on plan review. Keep operator setup, evidence and migration guidance with the change. Human review remains required for merge. |
| IV | Test permission denials, namespace changes, unsafe inputs, grounded rendering, expiry, races, receipt ambiguity and thread fidelity. Run the existing suites plus new PostgreSQL and protocol checks. |
| V-VI | Check the current scoped mailbox grant at discovery and before each effect. Require an active mailbox reply-AI grant and an explicit drafting or revision request. Keep separate exact send confirmation. Protect source text, credentials, draft facts and payloads under the existing role boundaries. |
| VII-VIII | Persist a fenced operation and a safe result. Claim recovery cannot replay a potentially dispatched model request or cross the single DATA boundary twice. Correlate inputs and outcomes by durable IDs without logging message content. |

Post-design review found no exception to the constitution. The lock order, grounding
constraints and retention boundaries are specified below and in the design artifacts.

## Project Structure

### Documentation

- [Research and decisions](research.md)
- [Data model and role access](data-model.md)
- [Telegram, mailbox, model and SMTP contracts](contracts/email-reply-generation.md)
- [QA and E2E quickstart](quickstart.md)

### Source code

- `src/eshopi_agent/bot/` - add reply command parsing, scoped operations and draft views.
  Extend the existing confirmation renderer and outbound repository for reply previews
  and atomic handoff, and keep the status lookup shared.
- `src/eshopi_agent/shared/` - add typed ownership, source reference, draft and thread
  values and their PostgreSQL mappings.
- `src/eshopi_agent/worker/` - add the mailbox-operation processor and reply drafting
  adapter. Extend the bounded IMAP subprocess and SMTP MIME path. Reuse the Worker loop
  and add reply-specific source authorization checks to the existing SMTP worker.
- `alembic/versions/`, `docs/credential-store-grants.sql`, `scripts/setup-env.ps1` and
  `scripts/validate-launch.py` - add the additive migration, scoped grants, opt-in and
  preflight checks. Keep deployment keys and per-account monitor settings intact.
- `tests/` - add fixture coverage at each application boundary, including the restricted
  database roles, and preserve the existing regression suites.

## Execution and Deployability

1. **Discovery and drafting authorization.** Add a small PostgreSQL queue for on-demand discovery and
   generation. A literal discovery request for an authorized alias returns a lookup
   reference. The Worker verifies the current active INBOX grant and reads only recent
   metadata. The user retrieves the safe result by lookup reference. Use the existing
   signed controls to manage the revocable mailbox reply-AI grant. With the grant active,
   enqueue explicit user requests to generate, regenerate or revise without a separate
   confirmation. Save the original mutation receipt, exact source, instructions and
   target draft revision. Apply literal edits locally against the current revision.
2. **Draft through a constrained model contract.** Read the verified original with
   read-only IMAP and exact UID/namespace checks. Minimize bounded subject and plain-text
   input. Check mailbox access and the bound reply-AI grant before fetching the content,
   at the model-dispatch fence, and before publishing the result. Use strict structured output
   for language, approved reply phrase identifiers and references to explicit user facts.
   Render the reply locally. Support English and Polish initially, with an explicit
   supported-language override or manual editing when an automatic draft is unavailable.
   The model supplies no free-form outbound assertions or routing fields. Successful
   regeneration uses a compare-and-set on the draft revision. Failed or ambiguous
   generation keeps the last usable version.
3. **Review and handoff.** Bind the source and reply-AI grants, current draft ID and revision, exact
   sender, recipient, subject and body and a digest of validated threading metadata to
   the send preview. In one transaction check the live source, reply-AI grant and sender, insert the
   existing receipt/job/payload, transition the draft to queued and purge draft content.
   A nullable unique draft link on the outbound job prevents a second queue entry
   even when competing confirmations have different receipt keys. Resolve ambiguous
   commits via scoped metadata.
4. **Send and revoke.** Preserve Feature 009 claim, lease, TLS and DATA handling. For a
   reply, verify its source and reply-AI grants and known current mailbox identity before the SMTP
   connection, while committing the DATA permit, and when verifying the live permit
   before transmitting. Serialize the typed thread fields in the existing MIME
   subprocess. The delivery status continues to mean SMTP acceptance, definitive
   failure, or uncertainty under Feature 009 semantics.
5. **Lock ordering and deployment.** For reply operations needing source authorization,
   lock the monitor task, monitor grant and account before the draft, operation or
   outbound job. Read the immutable IDs first without row locks and recheck under the
   locks. Reply-AI policy writes and live checks serialize on the account lock, keeping
   grant access read-only for the Worker. This matches the recurring monitor mutation order. Feature 009 manual
   sends retain account-first locking. Keep external calls outside transactions.
   Apply the migration and updated grants before enabling the separately controlled
   reply feature in Bot and Worker with `ESHOPI_EMAIL_REPLY_ENABLED`. Expose a
   protected `ReplyGenerationEnabled` profile setting and `-EmailReplyEnabled`
   Configure parameter for both roles. The Bot requires task management. The Worker
   requires its existing protected OpenAI model/key settings when either AI feature is
   enabled. Keep reply generation off by default and independent of classification.

## Verification Strategy

| Coverage | Planned evidence |
|---|---|
| Permission and identities | Direct requests with active mailbox reply-AI authorization, denial with monitoring or classification grants alone, reply-AI revocation before dispatch and publication, unauthorized actor/chat/bot, held/rotated monitor grant, wrong account, reused UID after namespace change, expunge and read-only flag/cursor invariants. |
| Grounding and data handling | English and Polish, supported override, missing facts, malicious originals and structured outputs, credential and contact filtering, and no raw original storage or model access to routing and sending. |
| Persistence | Restart, edit/regenerate/discard/expiry races, durable model fence, failed regeneration preserving draft, and SQL role denials. |
| SMTP integration | One job across receipt keys, ambiguous transaction recovery, thread/preview tamper, pre-DATA revocation, MIME thread headers, post-permit uncertainty, and unchanged manual-send behavior. |
| Release evidence | Complete locked QA with disposable PostgreSQL plus operator-observed E2E. Document live outcomes independently. |

## Complexity Tracking

No exceptions proposed. The asynchronous mailbox operation and separate payload boundary
keep credentials in the Worker, protect content under restricted roles, and preserve
the single PostgreSQL-backed send path.
