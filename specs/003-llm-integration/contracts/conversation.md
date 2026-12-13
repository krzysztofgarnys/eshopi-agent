# Conversation Interaction Contract

The Telegram adapter keeps Feature 002's authorization and recipient selection. An async
provider-independent operation accepts the system instruction and an ordered sequence of
user/assistant text, and returns generated text or a safe failure category.

| Input or state | Telegram result | Provider and history |
|---|---|---|
| Authorized private `/start` | `eshopi-agent is ready.` | No provider call or history update. |
| Authorized ordinary text, provider off | `Message received.` | No provider call or history update. |
| Authorized eligible text, provider on | One plain-text generated reply in the originating chat | One request. Add a pair only after confirmed delivery. |
| Invalid enabled configuration, provider failure, timeout, or unusable output | `I couldn't generate a reply right now.` | No retry or history update. |
| Oversized input | `That message is too long. Please shorten it.` | No provider call or history update. |
| Input contains a configured credential | Safe fallback | No provider call or history update. |
| Unauthorized, unsupported, or incomplete update | Silence | No provider call or history update. |
| Telegram delivery uncertain | Safe operator diagnostic | No replay or history update. |

Only application code dispatches replies. Model output is treated as plain text with no tools or
other actions.
