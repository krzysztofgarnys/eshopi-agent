# Data model - AI Email Reply Generation

## Identity and authorization

Use UUIDs for public references and PostgreSQL time for expiry and fencing. A source
snapshot binds the private scope (`actor_id`, `chat_id`, `bot_id`), monitored account ID
and generation, monitor task ID, current grant ID, and the mailbox name. For a selected
message it includes UIDVALIDITY and UID. Require positive IDs, INBOX and valid IMAP
integer bounds. Check live grant scope, action, account enablement and hold state before
external actions. Task and grant IDs are revocable snapshots without restrictive foreign
keys. A different known namespace invalidates the source.

A reply-AI grant binds the same actor, chat, bot, account ID and generation, and mailbox.
Bind each model operation and resulting draft to the grant ID used when requested.
Recheck the bound grant before retrieval, model dispatch, publishing, changes to the
draft, enqueue and SMTP submission. Discovery requires only the active monitor grant.
Revocation closes the grant permanently. A later grant receives a new ID and never
reactivates a draft or job bound to the old grant. Superseded drafts can be discarded or
expired so they cannot permanently block new requests for the same source.

## Records

| Record | Fields and invariants |
|---|---|
| `email_reply_ai_grants` | UUID, private scope, account ID and generation, mailbox, and activation and revocation timestamps. At most one active grant per scope and mailbox identity. Retain the grant ID and revocation state for historical work. |
| `email_reply_operations` | UUID, scoped origin receipt, kind (`discover`, `draft`, `regenerate`), source snapshot, reply-AI grant ID for generation and regeneration, optional requested draft ID and revision, state, safe reason, created/eligible/settled timestamps, claim token, lease deadline and optional model-dispatch time. One operation per original receipt, with five minutes of eligibility and a 45-second claim. An active generation is unique for its target source or draft revision. Index queued and expired claims. |
| `email_reply_operation_inputs` | Operation ID, supported-language override and bounded user-supplied facts and instructions. Purge on completion, failure, expiry or revocation. Raw original email is never written here or elsewhere. |
| `email_reply_message_refs` | Random UUID, discovery operation ID, source snapshot with verified UIDVALIDITY and UID, INTERNALDATE and bounded safe display subject, and expiry. Deduplicate results within a lookup. Expire lookup references and metadata after 24 hours using indexed Worker cleanup. A draft keeps its copied source identity so it can still be reopened or regenerated after the discovery list expires. |
| `email_reply_drafts` | UUID, immutable source snapshot and reply-AI grant ID, current revision, lifecycle state, created/updated/expiry timestamps and safe reason. Uniqueness for one open draft per scope, account generation, mailbox, UIDVALIDITY and UID. Seven-day deadline from the last successful create, edit or regeneration. Reads and failed regenerations leave the deadline unchanged. |
| `email_reply_draft_payloads` | Draft ID, current plain-text body and validated derived recipient, subject and thread tuple, with no arbitrary headers. A missing safe envelope or parent identifier can leave a reviewable draft with a safe send-blocked reason. Purge at discard, expiry or durable queue handoff. |
| `outbound_email_jobs` | Add nullable unique `reply_draft_id` referencing draft metadata. An ordinary send has no link. The existing job remains the authority for delivery state and appears in its existing scoped lookup. |
| `outbound_email_payloads` | Add nullable typed `in_reply_to` and bounded ordered `references` for a reply. Both populated for reply jobs and absent for ordinary sends, validated by the queue and Worker. Keep all message content under the existing terminal deletion rule. |

Bound the discovery result to 10 references, the displayed subject to 160 characters,
and the validated References list to 10 identifiers and 1,000 ASCII bytes including
separators. Require the parent ID last. Keep the existing Feature 009 message and
preview limits. Because draft metadata links to the delivery job through the unique
job column, avoid a second competing job reference on the draft.

## Lifecycle

| Record | Transition | Invariant |
|---|---|---|
| Operation | Queued → claimed → completed, failed, revoked or expired | Current private scope and source grant checked before IMAP. Check the bound reply-AI grant before reading content and at the durable model-dispatch fence. Fence late results and recognize only safe outcome codes. |
| Operation | Expired pre-dispatch claim → queued | Recover within the validity window. Read-only discovery can be retried. A generation with durable model dispatch and an unknown outcome is closed without repeating the call. |
| Draft | New → open revision 1 | Publish only with live source and reply-AI grants, verified operation fence and constrained valid output. Create under the one-open-draft uniqueness rule. |
| Draft | Open revision N → open revision N+1 | Edit or successful regeneration matches current revision, scope, live reply-AI grant and unexpired deadline. Commit exact new text and refresh expiry. Reject stale revisions. |
| Draft | Open → discarded or expired | Remove draft payload and invalidate approval. Worker cleanup is bounded. An already expired draft is ineligible even before housekeeping runs. |
| Draft | Open → queued | In one transaction check the reviewed draft, active mailbox and reply-AI grants, and current SMTP sender. Insert receipt and unique linked outbound job/payload, transition the draft and remove its payload. The job owns all later outcomes. |

Lock monitor task, monitor grant and account in that order for reply actions that need
mailbox access. Read the bound reply-AI grant under the account lock. Activation and
revocation acquire the same account lock before writing the grant, so Worker grant
access stays read-only. Acquire any draft, operation or job lock after the authorization
locks when a transaction needs both. Account
disable has only the account lock. Ordinary SMTP jobs continue account-first and
never take grant locks. Claiming an operation/job, recovery, and payload cleanup can
use their own row locks without then taking authorization locks. All external I/O
occurs outside the lock transactions. Reap an interrupted subprocess before handing
the Worker slot back.

## Migration and role boundaries

Add revision `0008_ai_email_reply` above `0007_smtp_email_sending`. Existing rows acquire
only nullable reply fields. Apply updated restricted grants during deployment and verify
access using the existing disposable-role fixture. Preserve existing ciphertext,
monitor cursors, counts, classification summaries, and outbound delivery history.

| Role | Additional access |
|---|---|
| Bot | Scope-filtered discovery result metadata, draft preview/edit data and operation results. Manage scoped reply-AI grants through confirmed policy commands. Insert direct user requests and essential ephemeral facts, update allowed draft fields and reuse outbound enqueue inserts. Read metadata for scoped queue recovery. |
| Worker | Read source scope and existing bound credential, claim reply operations, read and purge authorized inputs, write bounded discovery and rendered drafts, perform fenced cleanup, and use existing outbound send privileges. Read matching reply-AI grants under the account lock and read scope snapshots without needing the purged draft body. |
| Credential Operator | Retains protected credential and sender-profile rights. No access to new operations, references, draft or outbound message payloads. |
| Migration administrator | Apply schema and role grants. Runtime uses the restricted roles. |

Allow the Bot to read only the validated reply envelope, thread and text it needs for
drafting and enqueue. Preserve denial of IMAP/SMTP login and ciphertext, outbound
payload SELECT, Worker-only attempts, and classification content. Keep sensitive input,
payload, logs and backups under the existing restricted data and bind-parameter rules.
