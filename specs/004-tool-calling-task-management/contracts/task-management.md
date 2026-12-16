# Telegram and Tool Contract

## Telegram behavior

Task mode accepts ordinary private text from the configured user after operator opt-in. The bot
asks for a complete restatement when a request lacks essential details.

- “Create a reminder named Stock check with text Count shelves every 2 hours.”
- “Create a reminder named Close shop with text Check the till every day at 18:30 Europe/Warsaw.”
- “Create a reminder named Stock report with text Review stock every Monday at 09:00 Europe/Warsaw.”
- “List my tasks.”
- “Pause task Stock check.”
- “Resume task 9a5d2b37-6c8c-4c0a-a4e3-1d2b4d7ae501.”
- “Delete task Stock check.”

For pause, resume, and delete the selector is the exact name or displayed UUID, explicitly
present in the current request as a complete match. If multiple owned tasks match, ask for a
UUID. A UUID-shaped task name is addressed by its actual UUID. Ambiguous operations, targets and
schedules require clarification. A preview for a mutation names the action and shows all
normalized create arguments or the resolved task name and UUID. No changes occur at preview time.

## Five function proposals

The adapter sends only these tool names and schemas. Each validated argument document is a JSON
object. Reject unknown or duplicate keys and wrong types. Nullable required keys let the
application distinguish missing information from complete requests. The limits and values in
[data-model.md](../data-model.md) are canonical.

| Tool | Arguments | Application outcome |
| --- | --- | --- |
| `create_task` | Required keys `name`, `reminder_text`, `frequency`, `interval_value`, `interval_unit`, `weekday`, `local_time`, `time_zone`; nullable values. Interval takes whole positive `interval_value` and `minutes` or `hours`; daily and weekly use HH:MM and an IANA zone; weekly also takes ISO weekday 1–7. Inapplicable values must be null. | Show a preview; after explicit confirmation and commit, return created ID and configured state. Clarify missing or ambiguous values and explain invalid or unsupported schedules. |
| `list_tasks` | Empty JSON object. | Read without confirmation. Show all owned tasks grouped by type, including paused and held tasks. Include name, schedule, status, delivery authorization and full UUID. Fetch rows in bounded batches and send additional Telegram messages automatically when needed. |
| `pause_task` | Required key `selector`, exact name or UUID string, or null to request clarification. | Show a preview; after explicit confirmation and commit, report paused or already paused. Otherwise clarify, report missing, or report failure. |
| `resume_task` | Same selector contract. | Show a preview; after explicit confirmation and commit, report enabled or already enabled. Otherwise clarify, report missing, or report failure. |
| `delete_task` | Same selector contract. | Show a preview; after explicit confirmation and commit, report the removed ID. Otherwise clarify, report missing, or report failure. |

If an exact name matches several owned tasks, pause, resume, and delete present
numbered choices with each name, schedule, status, and ID. A standalone number in the next
task message selects one task for the original operation. The application binds the
choices to the actor, chat, bot, and original request. Choices expire five minutes after
the request or on restart. Selection is handled locally and produces the normal
confirmation preview for the selected task. The original request remains the idempotency
key. The selected preview has its own five-minute confirmation window.

The model receives no trusted IDs, confirmation material, prior task results, or credentials.
A confirmation never enters the model path, and ordinary input bearing the app's reserved
preview marker is rejected before inference.
A user's message may include a visible task UUID. Task mode does not include prior turns.
The model is instructed to propose zero mutations for questions, negations, and multiple or
mixed intents. Reject multi-call, unknown and malformed output independently. If a syntactically
valid mutation is proposed despite that instruction, the application may show only a stateless
preview. No task, confirmation-use entry, or receipt changes on the proposal path. The registry
dispatches only registered handlers with application-controlled effect metadata and authorization.

## Confirmation protocol

1. The application issues a complete plain-text preview, with the exact action and values in a
   canonical, readable body, and asks the user to reply directly with `/confirm` within five
   minutes of the original request. The tagged body starts with a reserved version marker and
   carries scope, the original
   delivery key and expiration. Authenticate the full preview with a process-local HMAC. Reject
   previews that cannot fit safely in one message, with no truncation of proposed fields.
2. The Telegram adapter accepts only an original, authorized private message with exactly
   `/confirm` after trimming. It must reply to the full unedited preview from this bot in the
   same chat. A copied, forwarded, quoted fragment, command with extra arguments, or mismatched
   reply is insufficient. Verify against trusted Telegram metadata, never user-supplied scope.
3. The application verifies the tag on the full body with a constant-time comparison before
   trusting any embedded data, then verifies expiry and current bot/user/chat scope,
   revalidates the frozen intent, and consumes the proposal identity before database I/O. It
   executes only that signed operation and UUID or normalized create arguments. No model call,
   selector re-resolution, or replacement arguments are accepted on confirmation.
4. A confirmation is single-use. The current process records consumption until expiry;
   restarting rotates the key. A durable receipt keyed to the original proposal delivery is
   claimed in the same transaction as the committed outcome. Replays produce a safe rejection
   or neutral already-processed message. A known failure requires a new request and preview.
   After an uncertain commit, verify by receipt and recommend a fresh list if unresolved.

## Reply and trace outcomes

Use application-authored success, empty, already-in-state, already-processed, preview,
clarification, unsupported, expired, invalid confirmation, missing, denied, unavailable,
or uncertain outcomes. Denied Telegram messages stay silent. A zero-call result gives fixed
guidance for one complete task request. State labels describe configuration. Never claim
execution or delivery. Use bounded plain text and disable link previews. Never automatically
retry a send with an uncertain outcome. Log time, actor, correlation, operation, and categorical
result with no task data, preview text, authentication tag, or signing key. Correlate confirmation
and execution with the original proposal without logging raw messages.
