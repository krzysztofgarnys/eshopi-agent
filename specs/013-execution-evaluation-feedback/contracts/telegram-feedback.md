# Telegram Feedback Contract

## Eligible results

In the existing authorized conversational-replies flow, show one positive and
one negative action on a current draft result. Keep the existing Review,
Revise, Discard, and Send actions. Reuse the current English and Polish rendering,
scoped view, and opaque message-bound callback tokens. No new standalone command
or Telegram-side identifier entry is required.

## Explicit feedback

| Interaction | Expected behavior |
| --- | --- |
| Positive | Save once and acknowledge without echoing draft content. |
| Negative | Show three predefined reasons, an optional comment path, and a way to submit without detail. Opening the chooser alone saves nothing. |
| Comment | Show the 400-character limit and guidance against including email text or credentials. Accept only a direct reply to the bound comment prompt in the same authorized scope. Never treat it as a command, revision instruction, or model input. |
| Invalid comment | Save no comment or rating for that submission. Offer a safe way to retry or submit negative feedback without detail. |
| Duplicate | Acknowledge the existing rating without changing its value or metadata. |
| Expired, superseded, foreign, or revoked | Save nothing and return a generic unavailable response. A stale comment reply must not fall through to ordinary model or draft handling. |

Every save must recheck the original view or prompt, Telegram actor, chat and
bot, mailbox source, reply authorization, and exact open draft revision. A
comment prompt inherits the earlier deadline of its parent view and draft.
Show neither the previous rating value nor draft details in denial responses.

Route replies to the Bot's distinctive localized feedback prompt before command
or model routing. The original message's author and private chat must match.
The prompt text only identifies the interaction type. The scoped, stored
message binding authorizes the target. An expired or missing binding consumes
the reply with the generic unavailable response even after view cleanup.

## Behavioral signals

Revise means an accepted AI revision request, after any required instructions.
Discard means the completed existing discard flow. Confirmed Send means the
existing confirmation committed the outbound job for the reviewed revision.
Opening a prompt, preview, or approval has no behavioral signal. An SMTP
delivery failure does not invalidate a previously confirmed-send signal.
