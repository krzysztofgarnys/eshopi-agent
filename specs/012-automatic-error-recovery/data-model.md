# Data Model — Automatic Error Recovery and Retry

Use an additive revision `0010_email_recovery`, and the repository's existing UTC database clock. Use the existing task ID and binding snapshots so old work cannot attach to a replacement grant.

## RecoveryEpisode

Use an `email_recovery_episodes` table. The schedule and classification records continue to own cursor and item progress.

| Canonical fields | Constraints and meaning |
| --- | --- |
| `RecoveryEpisode.id` | UUID primary key. Also the source ID for Telegram notices. |
| `RecoveryEpisode.occurrence_id` | Required for IMAP and null for classification. Links the existing retry occurrence to the episode and identifies the verified recovery batch's first send. |
| `RecoveryEpisode.task_id`, `RecoveryEpisode.account_id`, `RecoveryEpisode.grant_id`, `RecoveryEpisode.account_generation` | Required scope snapshot. Account generation uses the existing authorization generation type and bounds. Historical grant ID is a snapshot rather than a reference to a replaceable grant row. |
| `RecoveryEpisode.actor_id`, `RecoveryEpisode.bot_id`, `RecoveryEpisode.chat_id` | Required authorized Telegram scope, using existing ID domains and scope checks. |
| `RecoveryEpisode.operation`, `RecoveryEpisode.state`, `RecoveryEpisode.safe_reason` | Operation is IMAP or classification. State is active, recovered or stopped. The bounded safe reason comes from the recovery contract. Unique active episode by task and operation. |
| `RecoveryEpisode.failure_count`, `RecoveryEpisode.retry_count` | Nonnegative counts of consecutive known transient failures and admitted retries. Active and recovered rows have at least one transient failure. A first permanent classifier rejection can create a stopped row with both counts zero to hold that binding without entering backoff. |
| `RecoveryEpisode.first_failed_at`, `RecoveryEpisode.last_failed_at`, `RecoveryEpisode.next_retry_at`, `RecoveryEpisode.recovered_at`, `RecoveryEpisode.closed_at` | First and last failures are required and ordered. Active rows have a next due time and no close time. Terminal rows have a close time and no retry time. Recovery time exists only for a recovered row and equals its close time. Index eligible active classification retries by due time. |
| `RecoveryEpisode.claim_token`, `RecoveryEpisode.lease_until` | Both null or both present. Present only for an active classification retry. IMAP uses the existing occurrence claim. An expired classification claim with a durable submitting item settles that item as uncertain before further eligible work is considered. |

## Existing records

| Canonical fields | Constraints and meaning |
| --- | --- |
| `OccurrenceRow.ready_at`, `TaskRow.next_due_at` | IMAP retry readiness mirrors episode due time in the same transaction. The original task schedule anchors the next future slot after recovery. Keep existing execution ownership and due-slot uniqueness. A first count send arising from a validated recovered read stays eligible even if the original slot aged out. This exception is limited to the exact recovered occurrence and its batch. |
| `MailBatchRow.status`, `EmailClassificationRow.status`, `EmailClassificationRow.attempt_token`, `EmailClassificationRow.ready_at` | The batch retains the original grant and namespace. During classification recovery it can deliver a count independently. Deferred classification continues from per-message rows for the same scope after count delivery. Never reopen or resend a settled count batch. Preserve terminal outcomes, existing attempt bounds, and intent-before-provider semantics. |
| `ResultNotificationRow.source_kind`, `ResultNotificationRow.source_id`, `ResultNotificationRow.state` | Add `recovery_ongoing` and `recovery_success`. Both fit the existing length; unique source kind plus episode ID prevents duplicate enrollment. Existing claim, dispatch, delivery and uncertainty states apply. |

## Lifecycle and access

Create or update an active episode in the same transaction as the retryable outcome. Recheck current grants, task state and account generation before admitting work or an outbound notice. Close as recovered only after a validated success, or stopped when invalidated or permanently failed. Existing task lifecycle transitions cancel or make old scope ineligible immediately; bounded maintenance closes invalidated episodes that were not closed in the originating transaction. Follow existing audit and retention boundaries for safe metadata.

Use the existing lock order for task, grant, occurrence and account. When present, lock the episode before the classification item or result notification used by that transaction. Candidate reads do not hold locks across network calls. Worker writes episode rows and enrolls recovery notices. Bot reads the safe episode projection and uses its existing scoped notice access. Apply column and role grants in the repository grants script and exercise restricted roles using the existing fixtures. Credential operator does not gain access to recovery state.
