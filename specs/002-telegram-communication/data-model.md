# Configuration and Event Model: Telegram Communication

There is no persisted data. Validate runtime settings and normalize Telegram update metadata
before application policy sees it.

| Field | Constraints and use |
|---|---|
| `BotSettings.token` | Required nonempty credential from `TELEGRAM_BOT_TOKEN`. Reject obvious malformation safely and treat provider rejection as terminal. Transport only. |
| `BotSettings.authorized_user_id` | Required ASCII digits representing a positive integer from `TELEGRAM_AUTHORIZED_USER_ID`. Compare numeric values. Never infer identity from text. |
| `IncomingUpdate.sender_id` | Numeric provider sender ID, if present. Deny missing or nonmatching identity. |
| `IncomingUpdate.is_private` | True only for an explicitly private provider chat. Deny missing or other chat metadata. |
| `IncomingUpdate.reply_target` | Bound to the current checked incoming private chat. A missing target prevents sending. Text never supplies a destination. |
| `IncomingUpdate.kind` | Only supported new ordinary text or `/start` is eligible. Empty text, unsupported commands, non-text and edited updates are ignored. |
| `IncomingUpdate.correlation_id` | Use the provider update ID when available, otherwise generate a local value. Link the authorization and outcome logs. Do not persist it. |
| `PollingState.next_offset` | In-memory integer set past the highest handled update ID, including denied updates and replies with uncertain delivery. Do not issue another reply for a previously handled ID within the same polling session. |

Apply policy to normalized values. Recheck identity, chat privacy, and the current bound target
at dispatch. Log only allowlisted fields, with no token, raw payload, or message body.
