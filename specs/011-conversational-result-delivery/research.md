# Research and Decisions - Conversational Context and Automatic Result Delivery

## Result ownership and enrollment

**Decision.** Give the Bot a bounded result loop and PostgreSQL notice ledger. Add the
notice in the same transaction that creates a new operation in
`bot/email_reply_repository.py` or a linked outbound job in
`bot/outbound_email_repository.py`. Read terminal status from the existing rows.

**Rationale.** The Bot already owns private chat presentation, uses the Telegram
client, and can read safe scoped metadata. The Worker can keep its existing
settlement and authorization path. Transactional enrollment closes the gap between
creating an operation and registering its notice. A replay returns the prior record.

**Alternatives considered.** A Worker-owned sender would duplicate rendering and
require cross-role access to views. Periodically looking at all old outcomes would
require inferring enrollment and could notify for historic work. A separate service
or broker would introduce deployment work for one private chat.

## One automatic post per operation

**Decision.** Claim an eligible notice with a short recoverable lease, and commit a
fenced transition to dispatching before calling Telegram. Once dispatch may have begun,
keep its durable fence and record uncertainty if acceptance or settlement cannot be
proven. A claim recovered before dispatch can still post once. A definitive failure
also ends automatic delivery.

**Rationale.** Existing reminder and outbound delivery code already separates a
recoverable claim from an irreversible effect. The notice can use the same discipline
without changing reminder or SMTP state machines. A Telegram success can be recorded
with its outgoing message ID for interactive controls. An unverifiable call leaves
existing status and context-aware recovery available on user request.

**Alternative considered.** Retrying after a timeout can post a duplicate. Keeping
the database transaction open over Telegram cannot make the remote call atomic.

## Context and controls

**Decision.** Persist typed context and short-lived views for the reply workflow. Keep
the exact rendered list order and bind each button's opaque token to its action, view
and verified, Bot-authored message ID. Use a small English/Polish intent grammar.
Direct Telegram replies to known results provide an explicit anchor. Resolve all
targets and ordinals in application code. Ask for clarification when resolution is
ambiguous or unavailable.

**Rationale.** The existing free-form `Conversation` is separate from task/reply
routing. Saving a full transcript would increase retention and data exposure without
establishing the identity of a draft or email. The generic state needs scoped focus,
rendered anchors and notice outcomes. Only the email adapter interprets reply actions.

**Alternatives considered.** Model-first intent resolution would add input handling,
provider latency and nondeterminism to the common control path. Per-integration context
tables would duplicate scope, expiry and replay logic. Adopt neither for the MVP.

## Revisions and permission changes

**Decision.** Store the output draft revision at Feature 010 settlement. Bind
contextual requests and generated previews to that revision. Recheck it under the
existing mailbox/account/draft ordering. Only user actions advance focus. A late
result can present its own view or a safe stale notice without moving another focus.

**Rationale.** The existing regeneration input revision is different from the output
revision. Loading only the current revision when a delayed callback executes could
silently rewrite the wrong version. Legacy literal discard may remove an owned
revoked draft. Give contextual discard its own bound preview and recheck live grants
on confirmation, while preserving the explicit legacy cleanup path.

**Alternative considered.** Reuse bare draft IDs in button callbacks or copy the
approval key into storage. The existing direct confirmation lifecycle remains
appropriate. After a Bot restart the user can request a new preview from saved context.

## Grounded shortening and reuse

**Decision.** Support “make it shorter” by removing only explicitly marked optional
courtesy paragraphs from a generated draft. Persist the marks alongside its current
payload and clear them on literal edit. If the operation cannot shorten safely,
offer a literal edit. Use existing Feature 010 regeneration for other supported
instructions, preserving its grounding and language controls.

**Rationale.** The draft provider currently sees the original and new instructions,
with no previous body or provenance. Asking it to shorten can change substantive text
or even lengthen the result. A small deterministic transformation preserves substantive
text and needs no additional provider call or model history.

**Alternative considered.** Persist original emails, prompt history, or a full fact
provenance graph. The MVP requires none of those.
