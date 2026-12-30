# PostgreSQL operation inventory

This inventory covers application SQL, ORM writes, transaction ownership, and
deployment SQL after the readability refactor. The
[final architecture review](final-architecture-review.md) lists the remaining
boundaries that need separate approval.

The transaction owner is the call that opens a session or uses an existing one
for an atomic operation. Session-scoped helpers can take locks, flush, and stage
writes. Their callers decide when the transaction commits or rolls back. Database
time comes from [database_now](../src/eshopi_agent/persistence/database.py).

## Bot role

| Owner and helper | Reads and locks | Writes and transaction boundary |
| --- | --- | --- |
| [Task commands](../src/eshopi_agent/persistence/tasks/task_commands.py) | Account aliases, scope and grants, held state, owner-scoped tasks, mutation receipts. | Create and change operations insert the receipt and apply task, grant, schedule, and related cancellation updates together. The store verifies a receipt using a fresh session after an ambiguous commit. |
| [Reply request store](../src/eshopi_agent/persistence/email/reply_store.py) with [reply request helpers](../src/eshopi_agent/persistence/email/reply_requests.py) | Status, target selection, authorized policy, discovery/reuse history, open draft candidates, delivery status, and exact source and revision. | The Bot-role store owns policy, enqueue, draft-change, and feedback transactions and returns structured outcomes for Bot presentation. Receipt insertion, policy changes, temporary inputs, and notice enrollment use the owning session where applicable. Conversational routing uses named store methods for lookups. |
| [Draft feedback](../src/eshopi_agent/persistence/email/draft_feedback.py) | Locks and rechecks the exact draft, grant, and saved conversation view. | Inserts conflict-safely for the draft revision using the Bot feedback transaction. Comment clearing uses the caller's handoff or expiry transaction and preserves rating metadata. |
| [Outbound Bot store](../src/eshopi_agent/persistence/email/outbound_queue.py) with [sender lookup](../src/eshopi_agent/persistence/email/sender.py) | Approved sender metadata, scoped job status, receipts, and locked source, account, and draft authorization. | `enqueue` owns the atomic receipt, job, temporary payload, draft handoff, comment/payload purge, and notice registration where applicable. A separate receipt read handles commit ambiguity. |
| [Conversation context](../src/eshopi_agent/persistence/conversation/context.py) | Actor/chat/bot-scoped context, revision, receipt, bound views, and expiry. | `accept` records the context revision and update receipt. `set_focus`, view staging/binding, and bounded expiry use their own transactions or the supplied notification session. |
| [Result notifications](../src/eshopi_agent/persistence/conversation/result_notifications.py) with [result sources](../src/eshopi_agent/persistence/conversation/result_sources.py) | Source readiness, lease/token, authorized exact reply or job result, recovery scope, and earlier outage delivery. | Registration joins the source transaction. Claim leases work and settles expired dispatches. Prepare reads the source before locking the notice and records intent and any saved view. Telegram runs after that transaction. Finish checks the token and atomically settles the outcome and binds a verified view. |
| [Capability gap observations](../src/eshopi_agent/persistence/conversation/capability_gaps.py) | PostgreSQL clock for capture. `counts` groups by normalized capability ID in the actor/chat/bot scope, ordered by count descending and ID ascending. | `record` owns the short insert transaction after a signed Telegram confirmation, with a conflict-safe key consisting of that scope and the original request digest. Intent interpretation does not query gap storage. A successful response follows commit. Unverified commits can be retried safely. Bot can insert observations and candidate identity columns. The owner locks a pending category for review. Approval or merge sets its canonical report ID. Counts aggregate reviewed mappings and legacy rows in one scoped read. |

## Worker role

| Owner and helper | Reads and locks | Writes and transaction boundary |
| --- | --- | --- |
| [Scheduled store](../src/eshopi_agent/persistence/tasks/scheduling.py) and [run state](../src/eshopi_agent/persistence/tasks/run_state.py) | Due tasks, grants, eligible occurrences, account when required, claims and attempt state. | Materialization advances the schedule cursor with occurrence and missed-slot writes. Claim leases work. Permit writes intent and verifies an ambiguous commit in a new session. Finish and recover settle, hold, or retry according to the fenced state. |
| [Mailbox monitoring](../src/eshopi_agent/persistence/email/monitoring.py) | Pending batch, permitted account and credential state, cursor, UIDVALIDITY, classifications and dispatch eligibility. | Scheduled store owns prepare/read-finalization transactions. Helpers save cursor, notification batch, and classification staging atomically. Permit and finish update batch/attempt state in the scheduler transaction. IMAP runs between store calls. |
| [Classification](../src/eshopi_agent/persistence/email/classification.py) | Eligible items, exact claim/prompt, current grants, due recovery episodes, and namespace. | Scheduled store owns the enclosing session for selection, prompt pin/dispatch, result, recovery claim, and maintenance. Helpers update retry and terminal state and purge expired summary content. The provider call runs after the dispatch transaction. |
| [Recovery episodes](../src/eshopi_agent/persistence/email/recovery.py) | Current task/grant/account scope, locked active episode and recovery state. | The monitoring or classification transaction owns episode creation and lifecycle changes. `lock_recovery_episode_and_close_if_stale` can close and flush on grant mismatch. Failure and recovery notice registration use the same session. Maintenance closes stale episodes in bounded batches. |
| [Reply execution](../src/eshopi_agent/persistence/email/reply_execution.py) | Claim eligibility, account, source namespace, grants, exact draft revision, temporary input and selected prompt. | Separate store transactions claim, authorize access, pin/record model dispatch, publish references or draft and payload, settle failures, and expire data. Settlement removes temporary inputs. Network I/O is coordinated by [the Worker workflow](../src/eshopi_agent/worker/email_reply_service.py). |
| [Outbound Worker store](../src/eshopi_agent/persistence/email/outbound_execution.py) with [profile lookup](../src/eshopi_agent/persistence/email/sender.py) and [credential lookup](../src/eshopi_agent/persistence/email/credentials.py) | Due/expired jobs, exact claim and attempt, account, sender/profile, credentials, payload, and grants. | Claim creates a leased attempt. Prepare can settle invalid work. Permit records and verifies the DATA fence before the separate Worker service sends DATA through the SMTP adapter. Finish/recover settle or requeue eligible state and purge terminal payloads. Finish can verify settlement via a new session. |

## Credential operator, prompt owner, and shared infrastructure

| Owner and helper | Reads and locks | Writes and transaction boundary |
| --- | --- | --- |
| [Account store](../src/eshopi_agent/persistence/email/accounts.py) with [operator CLI](../src/eshopi_agent/worker/email_accounts.py) | Account and credential revision, key-check, and shared SMTP usage. | `provision` initializes/verifies key-check and inserts account and credentials. `set_password` locks and conditionally replaces the bound credential. `set_enabled` changes the enabled state and authorization generation. CLI verification is between the relevant calls. The [legacy import CLI](../src/eshopi_agent/worker/credential_admin.py) uses these same methods. |
| [SMTP profiles](../src/eshopi_agent/persistence/email/smtp_profiles.py) | The operator looks up account and profile, locks and rechecks expected account, profile and credential revisions. | `save` changes profile metadata and bound credentials under the same transaction, including both revisions for shared replacement. `disable` updates the profile under the account lock. |
| [Credential store](../src/eshopi_agent/persistence/email/credentials.py) | Key-check and integration/account-bound credential record; reads the old record when replacing. | `verify_credential_key(initialize=True)` can initialize the key check. `save_bound_password` inserts or conditionally updates ciphertext and credential revision. The caller owns the transaction. Encryption and binding validation remain in the credential cipher. |
| [Locked reply authorization](../src/eshopi_agent/persistence/email/reply_authorization.py) and [account lock](../src/eshopi_agent/persistence/email/account_models.py) | `locked_monitor` rechecks task, grant, account and namespace in order. `locked_source` checks the source mailbox. `active_grant` uses the caller's account lock and current scope. `lock_email_account` delegates to the restricted database function. | Read/lock helpers use the enclosing Bot, Worker or prompt-evidence transaction. |
| [Prompt versions and runs](../src/eshopi_agent/persistence/prompts/versions.py) | Owner authority, active/named version, activation and reports, and locked improvement request. | Register, begin/finish run, and improvement bookkeeping own short transactions. `transition` locks the capability seed and appends activation/restore only on explicit approval under matched reviewed evidence. |
| [Prompt improvement evidence](../src/eshopi_agent/persistence/prompts/feedback_evidence.py) | Metadata-only producer attribution and retained, authorized rating checks under the original monitor and reply grants. | Evidence reads and locks only. Proposal and evaluations run outside those sessions. [Improvement orchestration](../src/eshopi_agent/prompt_improvement.py) records candidate and pair through the prompt store. |
| [Database infrastructure](../src/eshopi_agent/persistence/database.py) | URL validation, engine/session configuration, and the PostgreSQL clock. | Engine disposal occurs on store exit. Caller owns each application transaction. |

## Database boundary audit

All application SQL, ORM writes, mappings, and session ownership under
`src/eshopi_agent/` are in `persistence/`. The Bot receives read projections
and passes its transaction-scoped notification callback to the result store.
The callback delegates reads to persistence helpers with the same session so
source authorization, notice fencing, and view staging remain atomic. Bot,
Worker, and operator entry points catch database exceptions to preserve their
existing failure handling. Worker startup also accepts the validated SQLAlchemy
URL returned by persistence. These callers build no SQL and own no sessions.

Outside the application package, Alembic and the deployment grants script
apply schema and role changes. The launcher preflight queries the database
using the role about to start, so it can reject invalid privileges or schema
before opening the corresponding service. Test fixtures own disposable
databases and verify behavior and role denials. See deployment links below.

## ORM mappings and metadata

All **32** mapped tables use [one declarative Base](../src/eshopi_agent/persistence/base.py).
The table map records current locations.

| Location | Runtime table mappings |
| --- | --- |
| [Task models](../src/eshopi_agent/persistence/tasks/models.py) | `tasks`, `mutation_receipts`, `reminder_delivery_grants`, `scheduled_occurrences`, `missed_occurrence_summaries` |
| [Scheduled attempts](../src/eshopi_agent/persistence/tasks/attempt_models.py) | `execution_attempts` |
| [Account models](../src/eshopi_agent/persistence/email/account_models.py) | `email_accounts`, `credential_records`, `credential_key_checks`, `email_smtp_profiles` |
| [Monitoring models](../src/eshopi_agent/persistence/email/monitoring_models.py) | `mailbox_sync_state`, `mail_notification_batches`, `email_classifications`, `email_recovery_episodes` |
| [Reply models](../src/eshopi_agent/persistence/email/reply_models.py) | `email_reply_ai_grants`, `email_reply_operations`, `email_reply_operation_inputs`, `email_reply_message_refs`, `email_reply_drafts`, `email_reply_draft_payloads`, `email_draft_feedback` |
| [Outbound models](../src/eshopi_agent/persistence/email/outbound_models.py) | `outbound_email_jobs`, `outbound_email_payloads`, `outbound_email_attempts` |
| [Conversation models](../src/eshopi_agent/persistence/conversation/models.py) | `conversation_contexts`, `conversation_views`, `result_notifications` |
| [Capability gaps](../src/eshopi_agent/persistence/conversation/capability_gaps.py) | `capability_gap_observations`, `capability_gap_categories` |
| [Prompt models](../src/eshopi_agent/persistence/prompts/models.py) | `email_prompt_versions`, `email_prompt_activations`, `email_prompt_evaluation_runs`, `email_prompt_improvements` |

## Deployment and verification

- [Alembic runner](../alembic/env.py) registers all mapping modules explicitly and uses `Base.metadata`. [Historical revisions](../alembic/versions/) own DDL, data migrations, seeds, and migration-specific grants. The head is `0016_workflow_engine`.
- [Deployment grants SQL](credential-store-grants.sql) configures role/table/column privileges and ownership and execution of `lock_email_account`. Keep role ownership, schema and grants together in any follow-up migration review.
- [Launcher validation](../scripts/validate-launch.py) uses the role's connection to read role, schema, tables, procedures, grants and credential key-check state. [Protected setup](../scripts/setup-env.ps1) invokes it for launch profiles.
- [PostgreSQL fixtures](../tests/fixtures/) create disposable schemas, roles and fixtures and exercise concurrency, migration, and authorization. The [manual E2E runbook](e2e-test-plan.md) covers operator setup and verification.

## Workflow transactions

- Owner publication uses `PostgresWorkflowDefinitions.save_revision` to serialize normalized revisions.
- Bot admission uses `PostgresWorkflowRuns.admit` to commit the receipt, run, and ordered steps together. Read-only catalog and status queries use the same scoped repository.
- `PostgresWorkflowSchedules.apply` and `.revoke` settle obsolete occurrences and change the grant, binding, and cursor atomically. `PostgresScheduledStore.handoff_workflow` owns the Worker transaction that completes the occurrence and admits its pinned run.
- `PostgresWorkflowExecution` owns claims, durable intents, step checkpoints, retries, and recovery. Final review and a hold on the matching schedule generation share one transaction. Provider calls stay outside write transactions.
- Migration 0016 preserves existing task and capability rows. Apply the [runtime grants](credential-store-grants.sql) as the database owner after migration, before starting the separate Bot and Worker roles. See the [canonical workflow schema](../specs/017-workflow-engine-foundation/data-model.md).

## Recommended debugger breakpoints

| Workflow | Breakpoint sequence |
| --- | --- |
| Capability reports and capture | [`_task_reply`](../src/eshopi_agent/bot/runtime.py) at exact command routing, [`TaskManagement.propose`](../src/eshopi_agent/bot/task_management.py) at the semantic interpretation branch, then [`PostgresCapabilityGaps.record` or `counts`](../src/eshopi_agent/persistence/conversation/capability_gaps.py). Inspect the canonical ID, scope and outcome, avoiding request text. |
| Task mutation | [`_apply_confirmed_change_once`](../src/eshopi_agent/persistence/tasks/task_commands.py#L495) for receipt and commit, then [`_verify_mutation_receipt_after_commit_error`](../src/eshopi_agent/persistence/tasks/task_commands.py#L526) after ambiguous commit. |
| Scheduled execution | [`execute_one`](../src/eshopi_agent/worker/execution.py#L86), [`_stage_dispatch_intent`](../src/eshopi_agent/persistence/tasks/scheduling.py#L467), then [`_apply_attempt_outcome`](../src/eshopi_agent/persistence/tasks/scheduling.py#L726). |
| Mailbox sync | [`prepare_mailbox_access`](../src/eshopi_agent/persistence/email/monitoring.py#L131) before IMAP, then [`_persist_mailbox_snapshot`](../src/eshopi_agent/persistence/email/monitoring.py#L268) for UID checks, cursor, batch and staging. |
| Classification and recovery | [`pin_prompt_and_record_dispatch`](../src/eshopi_agent/persistence/email/classification.py#L172), [`persist_classification_result`](../src/eshopi_agent/persistence/email/classification.py#L189), and [`lock_recovery_episode_and_close_if_stale`](../src/eshopi_agent/persistence/email/recovery.py#L64) when the grant changes. |
| Draft and feedback | [`record_model_dispatch`](../src/eshopi_agent/persistence/email/reply_execution.py#L167), [`publish_generated_draft`](../src/eshopi_agent/persistence/email/reply_execution.py#L236), then [`load_locked_feedback_payload`](../src/eshopi_agent/persistence/email/draft_feedback.py#L24) and [`insert_draft_feedback`](../src/eshopi_agent/persistence/email/draft_feedback.py#L67). |
| Confirmed SMTP send | [`enqueue`](../src/eshopi_agent/persistence/email/outbound_queue.py#L149), [`permit`](../src/eshopi_agent/persistence/email/outbound_execution.py#L381), and [`finish`](../src/eshopi_agent/persistence/email/outbound_execution.py#L436). |
| Credential and SMTP profile change | [`set_password`](../src/eshopi_agent/persistence/email/accounts.py#L97), [`save_bound_password`](../src/eshopi_agent/persistence/email/credentials.py#L67), and [`save`](../src/eshopi_agent/persistence/email/smtp_profiles.py#L132). Use revisions and outcome flags when inspecting state. |
| Result notice | [`claim`](../src/eshopi_agent/persistence/conversation/result_notifications.py#L90), [`prepare`](../src/eshopi_agent/persistence/conversation/result_notifications.py#L196), [`deliver_one`](../src/eshopi_agent/bot/result_notifications.py#L225), and [`finish`](../src/eshopi_agent/persistence/conversation/result_notifications.py#L234). |
| Prompt improvement and activation | [`run_improvement`](../src/eshopi_agent/prompt_improvement.py#L325), [`load_authorized_negative_ratings`](../src/eshopi_agent/persistence/prompts/feedback_evidence.py#L24), [`finish_improvement`](../src/eshopi_agent/persistence/prompts/versions.py#L150), and [`transition`](../src/eshopi_agent/persistence/prompts/versions.py#L298) only for explicit approval. |

Use those breakpoints on a disposable database. Pause outside locked transactions
for exploratory inspection when possible. Keep SQL parameters, credentials and
message or draft content out of debugger logs and recorded evidence.
