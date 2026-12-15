# Data Model: Email Integration

## Tables and invariants

| Record | Proposed fields and constraints |
| --- | --- |
| `email_accounts` | Immutable UUID, unique normalized nonsecret alias, immutable IMAP host, effective port and exact login, immutable opaque worker secret reference, enabled flag and authorization generation. Disable increments the generation. Rebinding host, port or login provisions a new UUID and reference and revokes the old account. |
| `tasks` and scoped grant | Add email task discriminator and account FK. Enforce mutually exclusive reminder text and account reference with a checked task type. Partial unique index on enabled email tasks by account, including held tasks. Generalize the existing grant relation with action, account and generation checks. Keep owner, actor, bot, destination, timestamps and existing grant IDs. |
| `mailbox_sync_state` | Primary key task ID, stable account ID, fixed inbox, current UIDVALIDITY, scanned-through UID (zero for empty baseline), cursor revision, timestamps and optional reset authorization tied to the observed replacement namespace. Pause preserves state. Delete removes live cursor. Use integer storage large enough for unsigned 32-bit IMAP values. |
| `mail_notification_batches` | UUID, originating task/account/occurrence, UIDVALIDITY, scanned range, count, bounded sorted UID membership while pending, delivery state, timestamps, first dispatch time, attempt budget and safe reason. Unique batch per discovery occurrence and at most one unresolved pending/dispatching batch per monitor. Clear exact membership at terminal settlement, retaining count, range and audit references. |
| `scheduled_occurrences` and `execution_attempts` | Keep current unique occurrence and fencing rules. Add a terminal completed status for baseline and empty checks, with distinct reasons and no attempt row. Associate email delivery attempts with stable batch ID across occurrences, while preserving the original per-occurrence attempt history. |

Use the existing metadata and Alembic chain. Extend the reminder-only task type,
payload, grant and occurrence checks in one migration after 0002. Preserve all prior
IDs, task state and execution history. Preserve historical batch evidence after task
deletion. Guard downgrade from destructive removal when email data already exists.

### Account identity and credential ownership

- Enforce a unique `(host, port, login)` tuple in PostgreSQL for all accounts. Normalize
  host spelling before storage, including case and a trailing DNS dot, and store the
  effective port explicitly, using 993 when omitted. Preserve the exact login sent to
  the server. Detect duplicates from the stored tuple without DNS lookups or provider
  alias discovery. An existing disabled record keeps its identity and is re-enabled
  through the existing account lifecycle.
- Enforce a unique, immutable `credential_ref` across enabled and disabled accounts.
  Store a canonical uppercase ASCII key using letters, digits and underscores so
  differently cased input cannot resolve to the same worker secret through distinct
  rows. Resolve it only from the authorized account row and send its secret only to
  that row's immutable endpoint and login. Rotation changes the value behind the
  existing reference. Rebinding to a different endpoint or login needs a fresh reference.
- A concurrent provisioning collision is a safe conflict. Preserve the winning row
  and return a categorical rejection without secrets or provider activity.

## Field references

These names identify the fields described above for migration and implementation traceability.
The logical scoped grant is stored in the existing `reminder_delivery_grants` table.
`mailbox_sync_state.observed_uidvalidity` records the namespace that must match the next
reset confirmation. `mail_notification_batches.ready_at` persists the retry time across
pauses or occurrences.

| Entity | Field references |
| --- | --- |
| `email_accounts` | `email_accounts.id`, `email_accounts.alias`, `email_accounts.host`, `email_accounts.port`, `email_accounts.login`, `email_accounts.credential_ref`, `email_accounts.enabled`, `email_accounts.authorization_generation` |
| `tasks` | `tasks.task_type`, `tasks.email_account_id`, `tasks.reminder_text`, `tasks.state` |
| Scoped grant | `delivery_grants.action`, `delivery_grants.email_account_id`, `delivery_grants.account_generation` |
| `mailbox_sync_state` | `mailbox_sync_state.task_id`, `mailbox_sync_state.account_id`, `mailbox_sync_state.mailbox`, `mailbox_sync_state.uidvalidity`, `mailbox_sync_state.scanned_through`, `mailbox_sync_state.revision`, `mailbox_sync_state.reset_uidvalidity`, `mailbox_sync_state.observed_uidvalidity` |
| `mail_notification_batches` | `mail_notification_batches.id`, `mail_notification_batches.task_id`, `mail_notification_batches.account_id`, `mail_notification_batches.originating_occurrence_id`, `mail_notification_batches.uidvalidity`, `mail_notification_batches.scan_from`, `mail_notification_batches.scan_through`, `mail_notification_batches.message_count`, `mail_notification_batches.pending_uids`, `mail_notification_batches.status`, `mail_notification_batches.first_dispatch_at`, `mail_notification_batches.ready_at`, `mail_notification_batches.attempt_count`, `mail_notification_batches.reason` |
| Execution history | `scheduled_occurrences.status`, `scheduled_occurrences.reason`, `execution_attempts.batch_id` |

## Transactions and state changes

1. **Activation** locks the task where it exists, the grant where present, and the
   account for scope validation, then writes the confirmed mutation and receipt
   atomically. A conditional uniqueness failure maps to the existing safe denial
   path. Authorized reset acknowledges the observed replacement namespace and
   requires another confirmation if that namespace changes again before baselining.
   Resume or replacement activation waits for any in-flight send on that account to
   settle or enter review. The preview for a held monitor discloses the unresolved
   outcome and permits only future batches.
2. **Read preparation** checks account generation and the current claim. A read
   result commits only if the task, grant, account, occurrence and cursor revision
   still match. Cursor advance and any pending batch insert are atomic, even for
   sparse ranges. A fresh worker reconciles an unknown commit from durable state.
3. **Dispatch** records the exact batch ID and token before any Telegram send.
   The batch and attempt are resolved together. For proved temporary rejection,
   keep the same pending batch within the original retry window and attempt cap
   across any resume or occurrence change. Permanent rejection or exhaustion
   records a failed batch and holds the monitor for operator attention.
4. **Recovery** keeps a never-sent or proved-unsent batch across pause, subject to
   its existing retry limits. Delete cancels undelivered work that has no active
   dispatch intent. Acknowledge, fail, or mark unknown for the original intent
   even after pause or deletion. A stale completion may settle its own evidence
   only while its original token is valid and may never hold a replacement grant.
   A reset with confirmed consent closes old unsent work and preserves evidence.

Use a consistent lock order for existing rows: task, grant, account, occurrence,
sync state, batch, attempt. Operator account changes lock only the account. They
invalidate future permits through the account generation and do not traverse task
locks. A previously authorized external operation may finish. Its original
outcome cannot authorize a different operation.
