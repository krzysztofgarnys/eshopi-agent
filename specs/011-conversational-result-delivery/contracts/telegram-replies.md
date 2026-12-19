# Telegram Contract - Conversational Email Replies

The existing authorized actor, private chat and bot scope applies to text, reply-to
context, callbacks, notifications and confirmations. Feature 010 literal forms
retain precedence and their existing responses.

## Text and buttons

These are supported forms and their Polish equivalents. Parsing permits common case,
spacing and punctuation variations. The app asks for a current selection or an
explicit instruction when it cannot identify one safe operation.

| English | Polish | Behavior |
|---|---|---|
| `Show me recent email in shop` | `Pokaż ostatnie e-maile z konta shop` | Start authorized discovery for the explicit alias. Return an acknowledgement and later the list in display order. |
| `Reply to the first email` | `Odpisz na pierwszy e-mail` | Select the ordinal from the replied-to list or the uniquely active list. |
| `Draft a reply to this message` | `Przygotuj odpowiedź na tę wiadomość` | Draft from the single selected message. An unselected multi-item list requires clarification. |
| `Show the latest reply` | `Pokaż ostatnią odpowiedź` | Open the latest eligible draft in the selected or named mailbox. Ask which mailbox when needed. |
| `Make it shorter` | `Skróć tę odpowiedź` | Remove marked optional courtesy text from the current revision, or ask for an explicit edit. |
| `Regenerate this reply in Polish` | `Wygeneruj tę odpowiedź ponownie po polsku` | Request Feature 010 regeneration for the bound current revision under active reply-AI permission. |
| `Discard this draft` | `Odrzuć tę wersję roboczą` | Open the scoped discard confirmation. |
| `Send this reply` | `Wyślij tę odpowiedź` | Open a complete send preview. Direct `/confirm` remains mandatory. |
| `Check the delivery status` | `Sprawdź status wysyłki` | Request the saved delivery outcome for the reply in focus. |

List results offer an action for each eligible message. Draft views offer **Review**,
**Revise**, **Discard**, and **Send** with localized equivalents. **Revise** pins the
displayed revision and prompts for instructions. Answer in plain English or Polish,
for example `Please ask for the order number` or `Poproś o numer zamówienia`.
An explicit language request such as `Write the reply in Polish` or `Odpowiedz po angielsku`
sets the reply language even when the original uses a different language.
For example, after **Revise**, `The parcel is in Krakow and its tracking number is 9999111.`
supplies two parcel facts for the draft. The Worker includes both as supplied, and
incoming email cannot add facts to that list. A revision such as
`Do not ask the customer for additional information` or `Bez dodatkowych pytań`
prevents the renderer from including follow-up questions.
A literal edit may use a separate
`Body:` block, and the body is treated as data. A local shortening or edit returns
the new revision immediately. A model-backed request receives a later terminal notice.

Accept an anchor only from a verified Bot result message in the same private scope.
Reject forwarded results, aliases outside live grants, and old or tampered tokens.
Resolve targets and revisions from durable views. If a button or direct reply has
lost its binding, request a current view without exposing original content.

## Automatic results

- A new eligible asynchronous operation is acknowledged immediately. Send at most
  one automatic terminal notice from the Bot to the originating private chat.
  Identify the workflow and authorized mailbox, with bounded list entries or a
  safe draft view and appropriate controls. Never make a UUID necessary to continue.
- Use the initiating interaction locale for delayed notices. Automatic publication
  does not alter a newer user focus. Match settled results to the exact operation
  and draft revision, even when subsequent operations have completed.
- When a result is stale, show status and a safe refresh path. When source permission
  was revoked, send only a content-free outcome to the still-authorized initiating chat.
  Skip any notice for a chat or actor no longer authorized. Use safe outcome codes
  and the existing status semantics for confirmed reply delivery jobs.
- A possible Telegram send with no verified message ID remains uncertain and is never
  automatically repeated. A received message with no stored binding has inactive
  controls. The user can request a fresh view or use an existing Feature 010 command.

## Compatibility and approvals

Keep the literal commands defined in the [Feature 010 Telegram contract](../../010-ai-email-reply-generation/contracts/email-reply-generation.md#telegram-interaction).
Ordinary Feature 009 sends and existing scheduled alerts retain their behavior.
No new notice is created for historical records. A contextual discard or send
preview binds the exact revision and current authorization. Send confirmation uses
the existing direct reply rules, five-minute window, 15-minute delivery deadline,
and shared SMTP handoff. A Bot restart invalidates earlier signed previews.
