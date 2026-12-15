# Scheduled Reminder Contract

## Telegram consent

Feature 004's direct `/confirm` reply remains the approval interaction. Create and resume
previews identify the exact reminder, recurrence, recurring send action, and trusted bot and
private destination. Only the authenticated preview can authorize recurring sends, and the
grant and first due time are recorded with the existing confirmation receipt. A grant covers
subsequent occurrences without another confirmation for each send. Pause and delete revoke
future dispatch. Resume provides a new grant when paused, held, or previously ungranted.

The worker sends only saved reminder text through the scoped bot and chat. It does not use
conversation history or ask a model to interpret the reminder. List and mutation replies
must distinguish the saved configuration, authorization, and hold status wherever that
distinction is shown. A grant or configured state alone is not delivery evidence.

## Worker lifecycle and configuration

Run the independent worker with `uv run --locked python -m eshopi_agent.scheduled_worker`
against the same migrated PostgreSQL instance as polling. Inject `ESHOPI_DATABASE_URL`,
`TELEGRAM_BOT_TOKEN`, and `TELEGRAM_AUTHORIZED_USER_ID` through the protected environment.
The application resolves the bot identity from the configured token. Workers in one
deployment use identical settings. Stop all related processes before changing the deployment
identity and restart them with the same new scope. Pending grants retain their original scope.

Startup validates configuration without exposing credentials. Shutdown stops new claims and
settles in-flight work within its deadline when possible. The worker logs time, initiating
actor, operation, task and occurrence identifiers, attempt number where applicable, and safe
categorical outcomes.
An expired grant claim and a possibly dispatched send are different recovery cases.

## Provider outcome boundary

| Evidence | Outcome |
| --- | --- |
| Telegram acknowledges the attempt and returns a message ID | Record delivered after the outcome commits. |
| Structured temporary rejection proves non-delivery | Retry within the approved delay and deadline, after rechecking authorization. In the initial Telegram adapter, structured rate limiting qualifies. |
| Structured permanent rejection | Record failure without another attempt. |
| Timeout, generic transport failure, or interruption after dispatch intent without durable delivery evidence | Verify where possible. If unresolved, record review required, hold future sends for that reminder, and suppress resend. |

A dispatch attempt makes at most one call through the sender boundary. Disable hidden adapter
retries. Do not retain provider exception text or response bodies in durable history or logs.
The standard Telegram send response confirms a successful send when received; it does not
provide a reliable lookup for an unacknowledged request. Record the validated message ID as
the provider reference on confirmed success. A stale claim or finalizer cannot make another
provider attempt.

## Scheduled handler boundary

Dispatch by registered task type. The application supplies the verified task and scope,
the stable occurrence ID, and the attempt budget. A handler receives that input through
a provider-neutral interface and returns confirmed success, proved temporary non-delivery,
permanent rejection, or uncertainty. The worker owns authorization and state changes.
The scheduler has no dependency on business payloads. An unregistered type produces a
safe history record without an external call. Preserve the type and structured outcome
as evidence for future analysis, with no business payload in history. Register only the
reminder type in production for this feature.
