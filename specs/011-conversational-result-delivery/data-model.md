# Data Model - Conversational Context and Automatic Result Delivery

The proposed migration follows Feature 010. Use PostgreSQL time for expiry and
leases. Telegram scope consists of positive signed-64-bit `actor_id`, `chat_id`
and `bot_id` and must match the current authorized private chat and bot.

## Records

### conversation_contexts

- **conversation_contexts.scope** — Unique actor/chat/bot tuple. Each scope has at
  most one current context.
- **conversation_contexts.focus** — Optional typed pointer to one current view,
  operation or draft revision. Only a scoped user interaction can replace it.
- **conversation_contexts.clarification** — Optional typed action and one bounded
  choice set from a view. Consume once and invalidate on focus change or expiry.
- **conversation_contexts.locale** — `en` or `pl`, with English as the fallback
  when the initiating request has no locale signal.
- **conversation_contexts.revision** — Positive, increasing value used to fence a
  follow-up or stale message delivery against a newer user selection.
- **conversation_contexts.update_id** — Highest processed Telegram update while the
  context is active. Durable mutation receipts deduplicate individual replayed events.
- **conversation_contexts.expires_at** — 24 hours after the last accepted user
  interaction. Background publishing does not extend it or set focus.

### conversation_views

- **conversation_views.scope** — Same private scope as the source and user context.
- **conversation_views.message_id** — Positive Telegram message ID when a Bot post
  was confirmed. Initially null. Unique within scope when present.
- **conversation_views.references** — Closed set of typed source references. An
  email list holds up to ten ordered opaque Feature 010 references. A draft view
  holds one draft ID and exact positive revision. Store no display subjects or bodies.
- **conversation_views.actions** — At most fourteen opaque per-action tokens for the
  recorded view and its typed targets. Use 128-bit random tokens within the Telegram
  callback field limit. Only the verified message to which each token belongs can
  activate it. Reject unknown or malformed tokens.
- **conversation_views.expires_at** — Earlier of 24 hours from creation and the target
  references' existing deadline. Expired views are ineligible before bounded cleanup.

### result_notifications

- **result_notifications.source** — Unique `(source_kind, source_id)`, with
  `reply_operation` and `reply_delivery` as the only kinds. Record immutable private
  scope and initiating locale. Enroll only on initial inserts while enabled.
- **result_notifications.state** — `pending`, `claimed`, `dispatching`, `delivered`,
  `failed` or `uncertain`. Terminal state and the source key act as the durable
  deduplication record for the life of the source.
- **result_notifications.claim_token** and **result_notifications.lease_until** —
  Fresh UUID and bounded 45-second lease for the live claim. A new claim can take
  over only before the durable dispatch fence. Expired dispatching rows settle
  as uncertain. Keep no lease for a terminal row.
- **result_notifications.dispatch_at** — Initially null. Set once in the fenced
  transition before any Telegram send. A non-null fence can never authorize a second
  post. A caller that cannot verify its own transition makes no send.
- **result_notifications.view_id** — Optional linked prepared view with no
  authorized controls until it is bound to the confirmed outgoing message ID.
- **result_notifications.safe_reason** — Closed reason code on unsuccessful posting
  or uncertain settlement. Record timestamps and safe evidence, with no wire payload.

### Existing records

- **email_reply_operations.result_draft_revision** — Nullable positive output
  revision, set with successful draft settlement in every publish path. Existing
  operations and discovery may have null. The existing regeneration input
  `draft_revision` retains its meaning and validation.
- **email_reply_draft_payloads.courtesy_spans** — Optional exact positions of generated
  courtesy paragraphs in the corresponding body. Allow at most two nonoverlapping
  spans contained in the validated body. Clear on literal edit and keep no spans when
  provenance is absent. Delete with the existing payload lifecycle.

## Transitions and locking

1. A new operation or confirmed reply job and its enrolled notice commit together.
   Job IDs, receipt keys and the existing queue deduplication remain authoritative.
2. Select terminal source outcomes in a bounded batch ordered by settlement, acquire
   notice claims with skip-locked row claiming, and perform protected lookups only
   for the active actor and bot. At prepare, validate original scope and live mailbox
   and draft permission. If the version is stale, show status with a safe refresh
   suggestion. If access was revoked, expose only a generic outcome to the still
   authorized originating chat.
3. Keep the existing monitor task, monitor grant, account and draft lock order.
   When a transaction also needs a notice or view lock, acquire it after authorization
   and source locks. A claim-only transaction releases row locks before source lookup.
   Context is locked first only in user transactions that combine context and effects.
   Notification dispatch never writes focus. Keep Telegram and provider I/O outside
   database transactions.
4. Bind the posted message ID, live fence and prepared view in one settlement. A
   missing binding leaves that view inactive. Report delivery uncertainty and leave
   a fresh explicit review or lookup available. Commit user mutation receipts with
   their effect, and prevent an older replay from restoring obsolete focus.

## Role access and migration

The Bot uses only its existing scoped reply, grant and safe delivery-status reads
plus the rights needed to write its new tables. The Worker records published revision
and courtesy spans under existing reply operations and payload access. It receives
no rights to context, views or the notification ledger. The Credential Operator
receives no new access. Apply the additive migration and revised role grants before
enabling the Bot switch. Preserve historical results without backfill or new notices.
