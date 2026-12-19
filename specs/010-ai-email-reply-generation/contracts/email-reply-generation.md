# Contracts - AI Email Reply Generation

## Telegram interaction

The following literal forms are proposed for the first implementation. IDs are UUIDs
displayed by the app. Each request is scoped to the authorized user and originating
private chat and bot. Lookups use the same generic response for unknown and foreign
references.

| Request | Behavior |
|---|---|
| `List recent email in shop` | Enqueue a bounded metadata lookup for the exact authorized INBOX alias. Return the lookup reference. |
| `Show recent email <lookup-id>` | Read lookup status or up to ten results containing alias, received time, bounded subject and opaque message reference. |
| `Enable AI reply drafting for shop` | Preview the mailbox policy and the bounded original subject, plain-text body, and user-provided instructions or facts that may be sent to the model for explicitly requested replies. Confirm the policy once for the exact authorized mailbox. |
| `Disable AI reply drafting for shop` | Revoke the mailbox policy through the existing confirmed permission controls. Pending work bound to that grant becomes ineligible. |
| `Draft a reply to <message-ref>` | With an active mailbox reply-AI grant, enqueue generation directly and return its request reference. Accept an optional explicit language and literal user facts block. |
| `Show reply request <request-id>` | Read the saved generation state, a safe failure reason or the resulting draft ID. |
| `Show reply draft <draft-id>` | Display the current draft with derived email fields, age and any send-blocked reason. |
| `Edit reply draft <draft-id>` with a `Body:` block | With active mailbox reply-AI authorization, save the locally extracted literal body directly against the current revision. Exclude the body from command interpretation. |
| `Regenerate reply draft <draft-id>` | With an active mailbox reply-AI grant, enqueue an AI revision directly for the original source and current draft revision. Accept optional revision instructions. A failed operation leaves that revision available. |
| `Discard reply draft <draft-id>` | Confirm permanent discard of the current open draft. Queued and terminal drafts cannot be discarded through this request. |
| `Send reply draft <draft-id>` | Preview the original mailbox account's configured SMTP From address, exact recipient, subject and entire draft. Bind the latest revision, current source and reply-AI grants, and validated thread digest. Direct `/confirm` within the Feature 009 five-minute window queues once. |
| `Check email delivery status for <job UUID>` | Use the Feature 009 lookup and its existing lifecycle labels. A queued draft can also display its linked job reference to the original scope. |

An edit, regeneration or send preview is bound to the current revision when requested.
Reject a stale revision at commit. Drafting and revision requests never queue mail.
The local body parser preserves content and line breaks and rejects unsupported controls.
Send preview validation requires the full content. Send approval scopes actor, bot, chat, source, effect, revision and
expiry. Unknown queue commits receive a verified scoped job reference only if durable
evidence exists. Logs and user-facing failures contain fixed codes and no provider
dump, model output or raw original. A blocked or stale reference requires a new
eligible lookup or explicit renewed permission.

## Worker to IMAP

- Reuse the trusted bound account and bounded read-only subprocess. Fetch only
  recent UIDs, INTERNALDATE and display subject for discovery. Exact retrieval
  uses the selected INBOX, UIDVALIDITY and UID, with BODY.PEEK for only required
  metadata and eligible plain text. Reject UID or namespace mismatch, expunged
  messages and unexpected responses. Do not write flags or move the monitoring cursor.
- Use one valid Reply-To mailbox when present, otherwise one valid From mailbox.
  Reject ambiguity, controls or unsupported mailbox syntax. Derive a single
  `Re:` prefix and accepted subject using local validation. Treat the address and
  thread as untrusted protocol data and display the derived address in the exact review.
- Derive `In-Reply-To` from one verified parent Message-ID. Assemble `References`
  from a validated bounded parent chain plus the parent. Use a single valid parent
  In-Reply-To as fallback when the parent has no References. Missing or invalid
  required parent identity blocks sending the draft as a threaded reply.
  [RFC 9051](https://www.rfc-editor.org/rfc/rfc9051.html#section-2.3.1.1) · [RFC 5322](https://www.rfc-editor.org/rfc/rfc5322.html#section-3.6.4)

## Worker to drafting provider

Recheck the bound mailbox and reply-AI grants before fetching original content, before
model dispatch and before publishing the result. Send a fixed system instruction and an isolated untrusted data object with bounded
subject and plain text, eligible user facts, and the explicit supported language
override when supplied. Exclude credentials, mailbox login, recipient/header data,
Telegram identifiers, attachments and prior conversations. Use no tools, no response
chaining, and `store=False`. Validate the strict response and all field relationships:

| Field | Accepted values |
|---|---|
| `language` | A supported language (`en` or `pl` initially), or a request for clarification. An explicit supported override takes precedence. |
| `phrases` | Bounded allowlisted IDs for neutral acknowledgement, relevant information requests and closing. The renderer owns the translated text. |
| `fact_ids` | Only exact IDs of facts explicitly provided by the user for this reply. Local validation rejects unknown IDs; the renderer includes those facts without changing their meaning or suggesting verification. |

Accept no free text for factual content, routing or tool actions. Render a neutral
draft or ask the user to clarify. Unsupported language, refusal, incomplete output
or injection-like data must leave previous drafts intact and disclose no raw model text.

## SMTP

Queue a validated reply using the confirmation and delivery mechanisms used by
`send_email`. Revalidate request scope and sender revisions plus the reply source and
reply-AI grants and known namespace before connecting and acquiring DATA. Store typed header values
only in the temporary outbound payload and revalidate them in MIME serialization.
A permit stays single-use. The Worker does not retry if the final outcome is uncertain.
Only the existing status lookup exposes the accepted, failed, revoked, expired or
uncertain result. A new approved draft can never replay the prior job implicitly.
