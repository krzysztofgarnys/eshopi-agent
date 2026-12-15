# Data Model: Scheduler and Background Worker

The existing [Feature 004 task fields](../004-tool-calling-task-management/data-model.md#task)
and mutation receipt stay in place. All instants are PostgreSQL `timestamptz` interpreted in UTC.
A nominal calendar wall time uses a separate field without a time zone. Terminal records never
store reminder text, raw provider errors, credentials, or confirmation material.

## Task

| Field | Constraints |
| --- | --- |
| `Task.next_due_at` | Nullable UTC instant identifying the earliest schedule slot not yet evaluated. NULL for legacy, paused, held, or ungranted definitions. A due cursor can remain in the past while an open occurrence is resolving. |

Index non-NULL cursor values with task ID as a tie-breaker. Lifecycle changes use the same
locked task row as dispatch authorization and recovery. Preserve Feature 004 physical deletion.

## DeliveryGrant

A current grant in `reminder_delivery_grants` grants recurring sends for one task. Only the
application can create it from a verified consent. Delete it with its task or on pause, and
replace it with a new UUID on authorized resume when a new grant is required.

| Field | Constraints |
| --- | --- |
| `DeliveryGrant.task_id` | Required task UUID, primary key and foreign key to the live task. Cascades on task deletion. |
| `DeliveryGrant.id` | Required unique UUID for this grant generation. Never reused. |
| `DeliveryGrant.actor_id` | Required positive BIGINT matching the task owner at consent and dispatch. |
| `DeliveryGrant.bot_id` | Required positive BIGINT from trusted bot identity. |
| `DeliveryGrant.chat_id` | Required positive BIGINT from trusted private-chat metadata. |
| `DeliveryGrant.action` | Required categorical value `send_reminder`. |
| `DeliveryGrant.authorized_at` | Required UTC instant of recorded consent. |
| `DeliveryGrant.held_at` | Nullable UTC instant for an execution hold. A held grant has no runnable task cursor. A newly confirmed resume replaces it. |
| `DeliveryGrant.hold_reason` | Nullable safe categorical reason. Required when `held_at` is set and NULL otherwise. |

Set the grant and cursor atomically with the existing mutation receipt. Scope applies to
the immutable reminder definition under the task ID. A later feature that edits definitions
must explicitly consider whether the change invalidates the consent.

## ScheduledOccurrence

A durable record in `scheduled_occurrences`. Keep task and grant IDs as copied identifiers
with no foreign key to the live rows. This preserves delivery evidence after deletion.

| Field | Constraints |
| --- | --- |
| `ScheduledOccurrence.id` | Required UUID primary key. |
| `ScheduledOccurrence.task_id` | Required copied task UUID. Unique together with `due_at`. |
| `ScheduledOccurrence.task_type` | Required immutable task type identifier copied from the definition. Nonblank text. A no-handler outcome retains the definition's type for review. |
| `ScheduledOccurrence.grant_id` | Required copied consent UUID for the generation that created this occurrence. |
| `ScheduledOccurrence.actor_id` | Required positive BIGINT copied from the grant. |
| `ScheduledOccurrence.due_at` | Required UTC scheduled instant. Unique together with `task_id`. |
| `ScheduledOccurrence.status` | Required enum `ready`, `claimed`, `dispatching`, `retry_wait`, `delivered`, `failed`, `canceled`, `missed`, or `review_required`. |
| `ScheduledOccurrence.claim_token` | Nullable UUID. Present only in `claimed` or `dispatching`. Rotate on every claim, including recovery. Also identifies the current dispatch attempt. |
| `ScheduledOccurrence.claim_until` | Nullable UTC deadline. Present only in `claimed` or `dispatching`. |
| `ScheduledOccurrence.ready_at` | Nullable UTC instant. Present only in `ready` and `retry_wait`. |
| `ScheduledOccurrence.updated_at` | Required UTC instant of the most recent durable transition. |
| `ScheduledOccurrence.reason` | Nullable safe categorical reason. Required for failed, canceled, missed, or review-required outcomes. |

`ready`, `claimed`, `dispatching`, and `retry_wait` are open. Enforce at most one open
occurrence per task with a partial unique index. Index eligibility by ready time and claim
expiry. Retain all terminal records; none transition back to dispatch. Initial claims and
reclaims that have no dispatch intent do not create an attempt. A canceled or skipped
pre-dispatch occurrence records a categorical reason.

## ExecutionAttempt

An attempt in `execution_attempts` is created before network dispatch and is completed with the
corresponding occurrence transition. The first attempt's timestamp anchors the retry window.

| Field | Constraints |
| --- | --- |
| `ExecutionAttempt.occurrence_id` | Required occurrence UUID, foreign key to durable history, part of the composite primary key. |
| `ExecutionAttempt.number` | Required integer 1 through 3, part of the composite primary key. Increment only when committing a new send intent. |
| `ExecutionAttempt.dispatch_token` | Required unique UUID matching the occurrence's dispatch ownership when inserted. Immutable. |
| `ExecutionAttempt.started_at` | Required UTC instant of the dispatch authorization decision and durable intent. |
| `ExecutionAttempt.status` | Required enum `dispatching`, `delivered`, `temporary_rejection`, `permanent_rejection`, or `uncertain`. |
| `ExecutionAttempt.finished_at` | Nullable UTC instant, NULL only while dispatching, otherwise at or after `started_at`. |
| `ExecutionAttempt.provider_reference` | Nullable text, 1–64 characters when present, required for confirmed reminder delivery. The Telegram adapter supplies a validated positive signed BIGINT message ID in canonical decimal form. |
| `ExecutionAttempt.reason` | Nullable safe categorical reason, required for rejections and uncertainty. |

Insert after successful application authorization for the exact task, grant, bot and chat
and an unexpired claim. Matching token, status and deadline are required for normal completion.
Recovery may resolve an expired dispatch to uncertain. Update its attempt, occurrence and
task hold atomically. Terminal history takes precedence over stale worker results.

## MissedOccurrenceSummary

A compact record in `missed_occurrence_summaries` without a foreign key to the removable
task. It covers contiguous skipped calendar or interval slots, or a run of invalid local
wall slots around a DST gap. A long calendar summary can cover nominal missed slots
without enumerating individual dates or reporting an exact count.

| Field | Constraints |
| --- | --- |
| `MissedOccurrenceSummary.id` | Required UUID primary key. |
| `MissedOccurrenceSummary.task_id` | Required copied task UUID. |
| `MissedOccurrenceSummary.task_type` | Required immutable task type copied from the definition. Nonblank text. |
| `MissedOccurrenceSummary.grant_id` | Required copied grant UUID. |
| `MissedOccurrenceSummary.kind` | Required enum `overdue` or `local_time_gap`. |
| `MissedOccurrenceSummary.first_due_at` | UTC lower inclusive bound, required for overdue and NULL for local-time gaps. |
| `MissedOccurrenceSummary.cutoff_at` | UTC upper exclusive bound, required for overdue and strictly after the lower bound. NULL for local-time gaps. |
| `MissedOccurrenceSummary.first_local_slot` | Nominal local timestamp, required only for a local-time gap. |
| `MissedOccurrenceSummary.last_local_slot` | Nominal local timestamp, required only for a local-time gap, at or after its first slot. |
| `MissedOccurrenceSummary.time_zone` | IANA zone from the task for local-time gaps only. NULL for overdue gaps. |
| `MissedOccurrenceSummary.recorded_at` | Required UTC instant. |

Write summaries and advance the task cursor under its row lock in the same transaction.
A dispatch-time missed decision for an already materialized slot updates that occurrence
instead. Use non-overlapping overdue ranges per grant as the cursor advances. If a known
local gap is recorded in the same pass, the range covers due instants and the gap record
covers wall slots without a due instant.
