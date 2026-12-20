# Recovery Contract

## Eligibility and timing

| Input | Treatment |
| --- | --- |
| Typed temporary IMAP connection/read failure | Retry the affected operation. Preserve the committed cursor. |
| Explicit classifier rate limit or another verified temporary non-acceptance | Retry eligible classification only, under its existing attempt and age limits. Parse a provider retry minimum if present and valid. |
| Credential, account, authorization, TLS/configuration or incompatible protocol failure | Record a permanent safe reason and stop automatic retries for the affected operation. Preserve existing explicit operator and namespace recovery paths. |
| Ambiguous model submission, worker loss after model intent, uncertain Telegram or SMTP send | Keep existing uncertainty rules. Exclude from automatic replay and retain safe evidence. |
| Invalid model content or an expired item | Settle the item under existing rules. These outcomes neither establish recovery nor admit a retry by themselves. |

An unexpected exception from the classifier call after submission intent settles
the attempt as `classification_unknown`. The Worker continues monitoring,
and the attempt is excluded from automatic resubmission. Coroutine cancellation
continues to propagate, and graceful Worker shutdown can finish settling the
in-flight attempt.

Use the approved 30-second exponential policy with up to 20% jitter and a 15-minute cap. A longer verified provider minimum wins. Persist one sampled delay per recorded failure. Reclaim at most one due attempt for an episode, even after downtime. Do not retry early when new mail or a Worker restart occurs. A due classification episode with no eligible work makes no provider request.

Scope checks cover an enabled task, live grant and matching account generation. For classification, also require classification authorization and the currently bound mailbox namespace. Apply existing classification disable policy without weakening any grants. A permanent configuration rejection stops classification work for that binding, including later scheduled items, while counts remain available where already authorized. Resume or reauthorize via existing controls after correcting the problem. Replacement, pause, deletion, manual holds and revocation suppress retries and unsent notices. Recovery never creates a grant or lifts a hold.

## Successful recovery

Commit the validated IMAP snapshot through the existing cursor and deduplication code. The IMAP scheduler returns to the next future original slot. The count from the recovered occurrence retains its first-send eligibility even when its original slot is past the ordinary late window. A successful classifier response after a valid recovery claim ends classification backoff. During classification recovery, send the original batch's count once through its existing delivery path and keep eligible classification rows. A deferred classification can update its existing stored outcome. It does not send a second count or a separate historical-summary message. Healthy classification retains its normal summary delivery. A namespace change and uncertain notification holds still apply.

## Telegram

At the third consecutive transient failure enroll one ongoing notice for the task's authorized scope. At success enroll one potential recovery notice, eligible for sending only if the corresponding ongoing notice is confirmed delivered. A recovery that races an in-flight ongoing notice waits for that notice's disposition. If ongoing delivery never started, suppress the stale notice. If it failed or is uncertain, suppress the recovery notice and never replay uncertain delivery. Suppress both on scope loss before dispatch.

Use plain text, the existing localized result rendering where locale is available, and no buttons. Show the authorized alias, affected operation, safe reason and retry state or recovery. Exclude host/login credentials, email bodies and raw provider details. Apply the same claim, dispatch and finish fences used by existing result notices. Permanent failures remain visible through existing safe execution or classification history.
