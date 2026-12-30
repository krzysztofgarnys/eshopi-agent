# Workflow Operator and Telegram Contract

## Protected import

Run the protected importer with the deployment-owner profile. The profile supplies `ESHOPI_DATABASE_URL`, `TELEGRAM_AUTHORIZED_USER_ID` and `TELEGRAM_BOT_TOKEN`. Use the same numeric actor and private-chat ID and the bot ID from the configured token:

```powershell
uv run --locked --no-env-file python -m eshopi_agent.workflow_admin import --actor <actor-id> --chat <private-chat-id> --bot <bot-id> <local-yaml-file>
```

The owner provisions the workflow for the deployment's authorized actor, bot and known private chat, following the scoped operator convention used by Feature 016. The scope comes from the protected operator context and never from YAML. The command prints `workflow-id@revision` on success. A rejected import reports a safe reason and identifies the section or step when known. Validation happens before publication. Import makes the revision available for selection. It grants no permissions and performs no execution or schedule change.

## Deterministic Telegram commands

Process exact commands only in the authorized private chat. A workflow reference is the definition slug plus its positive integer revision, in the form `workflow-id@revision`. A run reference is the UUID returned after verified admission.

| Command | Result |
| --- | --- |
| `/workflows` | Read-only scoped catalog with workflow identifiers, available revision numbers and current schedule binding if present. Empty and unavailable results are distinct. |
| `/workflow_run <workflow-id>@<revision>` | Signed preview of the exact one-run operation, resolved data actions, effects and trusted private destination. Reply directly with `/confirm` to admit. After a verified commit, return the run reference and queued status. An authenticated replay of the same original start returns the existing matching run reference. It starts no second run. |
| `/workflow_status <run-id>` | Scoped read-only status and step history with pinned revision, trigger, timestamps, attempts and safe reason codes. Cross-scope or absent identifiers receive the same safe response. |
| `/workflow_schedule <workflow-id>@<revision> <schedule>` | Signed preview for enabling or replacing one schedule per workflow. Shows cadence, pinned revision, permitted actions and destination. A direct `/confirm` saves the binding and scoped recurring grant. |
| `/workflow_pause <workflow-id>` | Signed preview for pausing the current binding. Confirmation revokes future scheduled dispatch for that grant generation. |

Schedule forms are `interval <minutes>`, `daily <HH:MM> <IANA-time-zone>` and `weekly <ISO-weekday-1-to-7> <HH:MM> <IANA-time-zone>`. Reuse existing validation and first-future-slot, DST and missed-slot policy. Enabling or rebinding creates a new generation and does not change already stored revisions or runs. Pause, grant revocation and rebind atomically cancel ready or claimed occurrences from the previous generation before handoff, clearing leases and settling the due cursor with the binding. A schedule confirmation is bound to the generation visible in the preview. After a schedule changes, request a fresh preview for the next change. A run whose handoff already committed retains its original revision and history. Revoking or replacing its grant stops its next protected step. An external call already permitted follows the existing outcome/recovery policy. An unresolved scheduled send holds that grant for future slots. The operator may explicitly reauthorize future slots using the schedule command. The held run stays in history and is never resent through that command.

Use the current signed-preview verification for scope, origin, reply, expiry, tamper and replay protection. Define workflow-specific confirmation operations, separate from legacy task mutation and from model tool definitions. A manual confirmation approves only that run. For manual starts, validate an authenticated replay of the same preview independently of the in-memory consumed-key cache. The existing durable receipt makes admission idempotent. Return an existing run only when the authenticated preview matches its scope, operation, definition, revision and original delivery. Expired, altered, foreign, or no-longer-verifiable previews receive the normal denial. The existing behavior for other confirmation operations is preserved.

If the commit acknowledgment is lost, check the receipt and matching run in a fresh session. Return a verified existing reference or say that admission is unverified. A valid repeat uses the same scoped receipt operation, with current authorization checked before any insertion. An unrelated receipt or inconsistent receipt/run pair fails closed. Recurring authority requires the explicit schedule confirmation. For each protected skill, the Worker rechecks configured actor and bot, scoped revision/run identity, applicable grant generation, previously reviewed action and target, and current domain policy. A separate domain approval still applies where required. If it is absent or inconclusive the step blocks. New in-workflow approval prompts and force-retry operations are outside v1.

A protected action whose scope cannot be resolved from the definition and trusted context before approval is outside v1 execution. Inputs or outputs can supply safe data but cannot select what private chat receives the report. Status and list never run skills, invoke the model or disclose raw step input, output or provider errors. Preserve existing routing for `/confirm`, `/skills`, `/gaps`, and existing task and reply commands.
