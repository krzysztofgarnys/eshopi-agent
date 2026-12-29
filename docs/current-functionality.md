# Current functionality

This inventory includes Feature 016 capability reporting and gap recording. Runtime behavior comes from the source and schema. Acceptance evidence comes from the tests and the feature verification records. The [product vision](product-vision.md) and [architecture](architecture.md) also describe future capabilities.

| Status | Meaning |
|---|---|
| Implemented | The repository contains a working runtime path. Live evidence is recorded separately. |
| Partially implemented | A broader product goal has a usable subset in the current application. |
| Planned | Described in the vision or feature documents, with no current runtime path. |
| Unverified | A live check or operating target has no confirmed result in the repository. |

## Functional inventory

| Capability | Status | Current behavior |
|---|---|---|
| Development and QA | Implemented | Pinned Python and uv, locked dependencies, Ruff, strict mypy, Pytest, separate PostgreSQL tests, and a GitHub Actions Quality workflow. The repository also includes Spec Kit and prepare, implement, and finalize Codex skills with human approval gates. [README](../README.md) · [Quality workflow](../.github/workflows/quality.yml) |
| Telegram communication | Implemented | Long polling for one configured numeric user ID in private chat. `/start` reports readiness. Ordinary text receives a fixed acknowledgment by default. Other slash commands and non-text updates are ignored, except for task-mode `/confirm`, `/skills` and `/gaps`. [Bot runtime](../src/eshopi_agent/bot/runtime.py) · [Reply policy](../src/eshopi_agent/bot/communication.py) |
| Conversational AI | Implemented, opt-in | OpenAI Responses API replies with a configurable system prompt and up to six delivered exchanges in memory. Input, prompt and reply text are capped at 2,000 characters. Generation failures use a fixed fallback. Restart clears the context. Task mode routes ordinary text to single-message task interpretation. [Conversation](../src/eshopi_agent/bot/conversation.py) · [README](../README.md#enable-openai-replies) |
| Recurring task management | Implemented, opt-in | Create reminders and monitors, list saved tasks, pause, resume, and delete. The bot shows the saved schedule, delivery authorization and available hold information. It asks for missing details or a unique target and reports mutation success after the database operation. [Tools](../src/eshopi_agent/bot/task_tools.py) · [Task management](../src/eshopi_agent/bot/task_management.py) |
| Scheduled reminders | Implemented | A separate worker sends saved reminder text through Telegram under a confirmed recurring grant. It runs with polling stopped and uses no LLM for reminders. [Worker runtime](../src/eshopi_agent/worker/runtime.py) · [Reminder contract](../specs/005-scheduler-background-worker/contracts/scheduled-reminders.md) |
| Email monitoring | Implemented | Provision several named IMAP accounts, keep per-monitor mailbox progress, and receive count-only notices for new INBOX arrivals. Account and monitor controls are independently scoped. [Email integration](../specs/006-email-integration/spec.md) · [IMAP adapter](../src/eshopi_agent/worker/email_imap.py) |
| Secure mailbox credentials | Implemented | Operator CLI, separate database roles, Fernet-encrypted passwords, encrypted-password replacement, account enable/disable, and a legacy cutover path. Recovery requires the original external key. [Credential quickstart](../specs/007-secure-credential-store/quickstart.md) |
| AI email triage | Implemented, opt-in; live verification pending | Separately authorize a monitor to classify new email and include short summaries in Telegram. PostgreSQL retains results and time-limited summary text. [Classification contract](../specs/008-ai-email-classification/contracts/classification.md) · [Verification record](../specs/008-ai-email-classification/quickstart.md#verification-record) |
| Operational review and extensibility | Partially implemented | Telegram lists saved status and supports recovery through confirmed resume. Authorized operators inspect durable execution history in PostgreSQL and can run on-demand prompt improvement. There are in-process tool and handler registries. A general history UI and runtime registry administration are future work. [Architecture](architecture.md) · [Worker runtime](../src/eshopi_agent/worker/runtime.py) |
| Skills and capability gaps | Implemented | In the authorized private chat, `/skills` shows implemented actions and their prerequisites. `/gaps` groups recorded gaps by capability and shows exact counts. Both commands make zero LLM calls. English and Polish requests can propose gaps from safe generic terms. An observation requires a direct reply with `/confirm` to the signed preview. Newly discovered categories appear after deployment-owner review. [Feature 016 contract](../specs/016-skills-registry-capability-gaps/contracts/telegram-capabilities.md) |
| Wider virtual employee capabilities | Planned | Authorized automatic replies, Allegro and other business integrations, multi-user access, and an administration dashboard. Broader operational memory, automatic prompt improvement, and versioned rules and workflows are also future capabilities. [Product vision](product-vision.md) |

## Telegram capabilities

Send these examples from the configured private account. The natural-language examples need task mode, a Responses model with function calling, and a migrated database. Replace names and aliases with ones from your deployment.

| Example | Expected result |
|---|---|
| `/start` | `eshopi-agent is ready.` |
| `/skills` in task mode | Read the code-defined catalog, including known blockers and approval requirements. |
| `/gaps` in task mode | Read the current actor, chat and bot's recorded capability gaps and counts. An empty history and an unavailable read have separate replies. |
| `Hello` with task mode off | Fixed acknowledgment or an OpenAI reply, depending on conversation configuration. |
| `Create a reminder named Stock check with text Count red mugs every 2 hours` | Preview an interval reminder. |
| `Create a reminder named Closing with text Close the shop daily at 17:00 Europe/Warsaw` | Preview a daily reminder in the specified zone. |
| `Create a reminder named Weekly stock with text Review stock every Monday at 09:00 Europe/Warsaw` | Preview a weekly reminder. |
| `List tasks` | Read every saved task, including paused and held tasks, without confirmation. The bot groups tasks by type and sends extra messages automatically when needed. Use the displayed UUID when names coincide. |
| `Pause Stock check`, `Resume Stock check`, or `Delete Stock check` | Preview the requested change for one uniquely identified task. An exact UUID can resolve a name collision. |
| `Monitor shop every minute` | Preview recurring read-only INBOX access and count-only alerts for the enabled, provisioned `shop` account. |
| `Enable AI classification for shop` | Preview expanded access for classification and eligible summaries. Requires the bot's classification flag. |
| `Disable AI classification for shop` | Preview a return to count-only alerts on the same monitor. This control remains available with the classification flag off. |
| `/confirm` as a direct reply to a current preview | Approve the exact operation shown, including any recurring authorization. The preview expires after five minutes. |

Intervals use positive whole minutes or hours. Daily and weekly schedules require `HH:MM` and an IANA time zone. Weekly schedules also require a weekday, represented internally as ISO 1–7. In direct requests, explicit trailing phrases such as `every minute` and `every hour` mean one unit. Singular and plural structured units normalize to stored minutes. Conflicting or incomplete cadences require clarification. After a clarification, resend the full instruction in one message. Questions, negations, and ambiguous or invalid requests cannot commit a task mutation. [Schedule validation](../src/eshopi_agent/bot/task_tools.py) · [Task contract](../specs/004-tool-calling-task-management/contracts/task-management.md)

## LLM tools

| Tool | Responsibility | Confirmation |
|---|---|---|
| `create_task` | Save a reminder name, reminder text, and validated recurrence. | Required |
| `list_tasks` | Read all of the caller's saved reminders and monitors in bounded database batches. The bot includes the schedule, status, delivery authorization and full UUID for each task. | None |
| `pause_task` | Pause one saved task and revoke its future delivery authorization. | Required |
| `resume_task` | Resume a paused, held, or ungranted task under fresh authorization where needed. A paused email monitor resumes count-only. | Required |
| `delete_task` | Delete the saved definition and revoke future execution. Durable scheduler history remains available to operators. | Required |
| `create_email_monitor` | Use an existing enabled account alias and a recurrence to create a count-only INBOX monitor. Credentials are provisioned separately. | Required |
| `enable_email_classification` | Replace one monitor's current grant with the scoped grant for content classification and eligible summaries. | Required |
| `disable_email_classification` | Replace the classification grant with a count-only grant and invalidate outstanding classification work under the old grant. | Required |

The task adapter sends the current instruction and fixed tool schemas to OpenAI. It accepts at most one structured proposal from one model request, without a tool-call loop. The reusable executor validates the registered operation, strict Pydantic arguments, source evidence, and application authorization. It issues a signed preview for writes and checks the exact operation, Telegram actor, private chat, bot, and expiry on confirmation. The mutation and a receipt keyed to the original proposal commit together, preventing replay across restarts. Confirmation makes no model request. The worker's separate classifier has a strict response schema and zero tools. [Tool executor](../src/eshopi_agent/bot/tools.py) · [Bot model adapter](../src/eshopi_agent/bot/openai_llm.py) · [Confirmation](../src/eshopi_agent/bot/task_confirmation.py) · [Classifier adapter](../src/eshopi_agent/worker/openai_email_classification.py)

## System architecture

| Component | Responsibility |
|---|---|
| `eshopi_agent.bot` | Telegram polling, private-user checks, optional conversation, LLM tool proposals, signed previews, and confirmed task writes. [Source](../src/eshopi_agent/bot) |
| `eshopi_agent.worker` | Claim and recovery loop, handling and delivery, worker-side IMAP and optional OpenAI classification adapters, and summary maintenance. The operator credential commands live in this package. [Source](../src/eshopi_agent/worker) |
| `eshopi_agent.shared` | Task domain types, schedule calculations, Telegram identity, database settings, and SQLAlchemy schema mappings. [Source](../src/eshopi_agent/shared) |
| PostgreSQL and Alembic | Durable definitions, authorization, deduplication, work state and audit evidence. PostgreSQL coordinates worker instances. Compose supplies the local database and a named volume. [Migrations](../alembic/versions) · [Compose](../compose.yml) |
| External services | Telegram receives commands and delivers replies or worker alerts. IMAP supplies authorized mailbox data. OpenAI handles optional conversation, task proposals, or separately authorized classification. The bot and worker start independently from the same Python codebase. [Architecture](architecture.md) |

The scheduler handles time, identity, claims, authorization and outcomes. Worker dispatch maps the registered task type to its preparation and delivery functions. The current registrations are `reminder` and `email_monitor`. Email-specific logic lives in the handler and repositories. A future handler needs its own validation and authorization policy plus runtime registration. Execution history provides structured evidence for future evaluation. [Worker dispatch](../src/eshopi_agent/worker/execution.py) · [Runtime registrations](../src/eshopi_agent/worker/runtime.py)

## Background task lifecycle

1. **Authorize and schedule.** A confirmed create or resume grants the exact recurring action, private destination and applicable account scope. A current grant covers each scheduled occurrence. An interval starts one interval after authorization. Calendar schedules use the next matching local time. Repeated local times use the earlier instant and missing daylight-saving times are skipped. Older pre-scheduler definitions require a confirmed resume. [Scheduling](../src/eshopi_agent/shared/scheduling.py) · [Reminder contract](../specs/005-scheduler-background-worker/contracts/scheduled-reminders.md)
2. **Materialize and claim.** The worker uses PostgreSQL time and advances the next-due cursor in the occurrence transaction. There is at most one open occurrence per task. Recovery considers the latest unstarted slot within five minutes and summarizes skipped slots with bounded work. An open occurrence can cause later slots to be skipped. Workers claim rows using `FOR UPDATE SKIP LOCKED` and a 30-second fenced lease. [Scheduler repository](../src/eshopi_agent/worker/repository.py)
3. **Prepare and dispatch.** The worker checks current task state, grant, actor, bot, destination, and applicable account scope. A separate transaction records dispatch intent before the Telegram call. Provider calls run outside the transaction. Acknowledged sends persist a delivery reference. Mailbox baseline or empty scans can finish as `completed` without sending. [Execution](../src/eshopi_agent/worker/execution.py) · [Email repository](../src/eshopi_agent/worker/email_repository.py)
4. **Retry or hold.** Telegram sends have up to 10 seconds per call. Proved temporary non-delivery can retry within a 10-minute window, for up to three attempts, with minimum delays of 30 seconds and two minutes or a longer provider delay. Permanent rejections end the attempt sequence. An unacknowledged or expired dispatch can be recorded as `review_required`, hold future sends, and suppress replay of that occurrence. Review the outcome and confirm resume for future slots. [Execution policy](../src/eshopi_agent/worker/execution.py) · [Telegram adapter](../src/eshopi_agent/worker/telegram_delivery.py)
5. **Recover and stop.** After a restart a worker can reclaim expired pre-dispatch work. Stale claims cannot settle another worker's attempt. Pause, deletion, or grant changes stop future authorized work. A call that already crossed the provider boundary can still settle. SIGINT or SIGTERM stops new work and allows bounded in-flight processing to settle when possible. [Worker runtime](../src/eshopi_agent/worker/runtime.py) · [Scheduler verification record](../specs/005-scheduler-background-worker/quickstart.md#verification-record)

## Email monitoring and AI classification

**Count-only monitoring.** Provision a trusted IMAP endpoint using a password or app password. Each monitor uses the provisioned account's INBOX through verified implicit TLS. The worker selects the mailbox read-only and scans UIDs. The first successful scan establishes a baseline and suppresses existing mail. PostgreSQL stores the UIDVALIDITY namespace, a cursor, and pending notification batches atomically. Scans handle sparse ranges in bounded windows of up to 256 UID positions. A namespace change holds the affected monitor for an explicitly authorized rebaseline. Batches and cursor state survive restart, and unknown Telegram outcomes are held for review. A normal alert contains the alias and new-message count. [IMAP adapter](../src/eshopi_agent/worker/email_imap.py) · [Monitoring contract](../specs/006-email-integration/contracts/monitoring.md)

**Classification scope.** A separate confirmed grant permits bounded INBOX content reads, OpenAI classification and a Telegram notification to the same private destination. The worker checks scope before content retrieval, submission and delivery. It uses read-only partial `BODY.PEEK` reads of the subject and an eligible inline plain-text part. Attachments, HTML-only content, unsupported formats, and unsafe or oversized inputs are excluded from model processing when ineligible. Only the minimized subject and body accompany the classifier instruction. Application-supplied aliases, identity, credentials, sender fields, and conversation history are excluded from the input. [Content retrieval](../src/eshopi_agent/worker/email_imap.py) · [Classification contract](../specs/008-ai-email-classification/contracts/classification.md)

**Limits and recovery.** The worker selects up to five classification UIDs per batch and makes at most five model requests per claim. The minimized subject is limited to 240 characters and the body to 4,000. Each model call has an eight-second budget and classification preparation has a 25-second budget. Cursor advancement accounts for the UID batch cap. Selected work that cannot finish within the claim remains durable and can be reclaimed. Known retryable rejections are bounded. Uncertain model submissions are settled without automatic replay and appear as unclassified outcomes. [Classification preparation](../src/eshopi_agent/worker/email_classification.py) · [Work repository](../src/eshopi_agent/worker/email_work_repository.py)

**Results and retention.** Labels are Important, Requires response, Informational, Spam, and Unclassified. The Telegram alert uses application-authored counts and may include a validated AI paraphrase of up to 240 characters for each eligible Important or Requires response message. Local filters withhold unsafe or recognizably copied summaries while preserving valid categories. The worker stores classification outcomes, safe reason codes, and accepted summaries. It persists no raw email content or raw model response. Summary text expires after 30 days and worker maintenance clears expired text in bounded pages. Categories and deduplication metadata remain. Application expiry governs the active database. Telegram history, provider retention, and backups have separate lifecycles. [Classification code](../src/eshopi_agent/worker/email_classification.py) · [Retention code](../src/eshopi_agent/worker/email_work_repository.py)

**Disabling classification.** A confirmed disable supersedes the classification grant and leaves the task, recurrence, account, and mailbox progress in place. Pending work under the superseded grant cannot proceed under the replacement. Settled outcomes and summaries remain under the normal retention policy. Turning off the worker's deployment flag leaves the grant in place and can hold a classified monitor with `classification_unavailable`. Use the confirmed Telegram operation to return the monitor to count-only. Pausing, deleting, or disabling an account revokes relevant future activity. Resuming a paused monitor starts with count-only authorization. [Task repository](../src/eshopi_agent/bot/task_repository.py) · [Worker repository](../src/eshopi_agent/worker/repository.py) · [Classification contract](../specs/008-ai-email-classification/contracts/classification.md)

**Automatic recovery.** Known transient IMAP failures reuse the existing occurrence and preserve the cursor. Classification backoff lets authorized counts continue while eligible model work waits. Retry state survives restart, and a validated recovery returns the affected operation to its usual cadence. The Bot issues one ongoing-failure notice after three failures and a recovery notice when the ongoing notice was delivered. Permanent classifier configuration failures appear in the task list while authorized counts can continue. Pauses, revocations, existing holds and uncertain deliveries still require their existing handling. [Feature 012 contract](../specs/012-automatic-error-recovery/contracts/recovery.md)

**Execution evidence and draft feedback.** Classification and AI reply-generation records keep a safe provider-reported model identifier and measured call duration when available. Telegram draft results accept one rating per authorized revision. Negative feedback supports a reason or a short private comment. The application purges comments with the associated draft content. Accepted AI revisions, completed discards, and confirmed outbound handoffs are traceable through the existing records. [Feature 013 data model](../specs/013-execution-evaluation-feedback/data-model.md)

**Prompt evaluation and activation.** The deployment owner can register a candidate, run an on-demand comparison on reviewed synthetic cases, and explicitly activate or restore a prompt. Classification and safety checks are deterministic. Eligible replies receive a structured quality verdict from a separately configured judge model using the existing provider client and key. Each run records the SHA-256 dataset and applicable judge prompt identities. New production model work records its selected prompt revision on the existing execution record. [Operator quickstart](../specs/014-prompt-versioning-ai-evals/quickstart.md)

**Prompt improvement.** The deployment owner can request one inactive candidate using eligible synthetic evaluation failures or scoped, structured reply ratings. Both prompts run on the same reviewed dataset revision. A comparison with no measurable gain reports **No improvement demonstrated**. A reviewed reason-code-to-case association determines whether a feedback theme has synthetic coverage. The workflow leaves activation to the separate explicit operator command. [Feature 015 quickstart](../specs/015-prompt-improvement-agent/quickstart.md)

## One-time outbound email

An authorized private Telegram user can review and confirm a one-time plain-text email
from a configured SMTP account, then check its status by job reference. The worker
submits independently of Telegram polling. SMTP acceptance, definitive failure, expiry,
authorization changes and uncertain outcomes are recorded as distinct statuses.

The Credential Operator can choose shared or separate IMAP and SMTP credentials and
verify the configured endpoint without sending mail. Shared passwords use the explicit
`replace-shared-password` command, which validates both endpoints before updating both
bindings. Existing IMAP-only accounts continue to use `replace-password`. See the
[SMTP setup and usage instructions](../README.md#send-a-one-time-email-from-telegram).

## Database inventory

| Entity | Responsibility |
|---|---|
| `tasks` | Task identity and owner, type, saved reminder or account reference, recurrence, lifecycle state, and next due time. |
| `mutation_receipts` | Durable idempotency keys for confirmed Telegram mutations. |
| `reminder_delivery_grants` | Scoped recurring permissions for reminders, count-only monitoring, and classification. Stores user/bot/chat scope, email account generation where applicable, and revocation or hold state. |
| `scheduled_occurrences` | One durable record per materialized scheduling slot with task type, grant, claim, outcome, and reason. |
| `execution_attempts` | Fenced Telegram dispatch attempts, timestamps, status, safe failure reason, and acknowledged provider reference. |
| `missed_occurrence_summaries` | Bounded evidence of skipped occurrences, including relevant schedule gaps. |
| `email_accounts` | Alias, normalized host, effective port, protected exact login, enabled state, and authorization generation. |
| `mailbox_sync_state` | Per-monitor INBOX namespace, scan cursor, and synchronization or rebaseline state. |
| `mail_notification_batches` | Durable mailbox work and notification deduplication, with occurrence, UID scope, grant, count, status, and safe outcome. |
| `credential_records` | Account-linked Fernet password ciphertext, envelope version and revision. |
| `credential_key_checks` | Deployment key-verification data. The Fernet key is supplied outside PostgreSQL. |
| `email_classifications` | Worker-only per-message work and outcome rows linked to a batch and grant, including category, reason, and optional summary and expiry. |
| `alembic_version` | Alembic's installed schema revision marker. |

The migration chain adds task management (`0001`), scheduler history and grants (`0002`), email monitoring (`0003`), credential storage and cutover (`0004`, `0005`), classification (`0006_email_classification`), and SMTP submission (`0007_smtp_email_sending`, current head). [Current ORM map](database-operation-inventory.md#orm-mappings-and-metadata) · [Migration files](../alembic/versions)

## Security and credentials

- **Telegram and the model.** The application derives actor and chat from Telegram and enforces consent independently of model output. Allowlisted tools accept typed parameters and cannot execute arbitrary code, SQL, shell commands, or replies to email. Email and model output are untrusted. Requests use `store=false`, with applicable provider data controls still in effect. Structured logs carry safe operation and outcome codes and relevant identifiers. [Bot authorization](../src/eshopi_agent/bot/runtime.py) · [Classification contract](../specs/008-ai-email-classification/contracts/classification.md)
- **Database privileges.** Deploy the application with separate nonowner `eshopi_bot`, `eshopi_worker`, and `eshopi_credential_operator` roles. The bot can read limited account metadata and manage task-scoped state. Its grants exclude usernames, ciphertext, the key verifier, and classification rows. A restricted non-login `eshopi_account_lock` role owns the narrow account-locking function. Only the worker runtime gets mailbox decryption and classification access. [Grants](credential-store-grants.sql)
- **Password storage and updates.** The exact username is a protected database field. A unique constraint covers normalized host, effective port, and exact login. The external Fernet key is available to the worker and credential operator. Each encrypted password is bound to the account, integration, endpoint and revision. Key and envelope checks fail closed. Replacement uses a conditional revision update and preserves mailbox progress and grants. To correct a login, provision a new account and authorize a fresh monitor. Key rotation is deferred. [Credential crypto](../src/eshopi_agent/worker/credential_crypto.py) · [Credential store](../src/eshopi_agent/persistence/email/credentials.py) · [Operator CLI](../src/eshopi_agent/worker/email_accounts.py)
- **Provisioning.** Run `uv run --locked python -m eshopi_agent.worker.email_accounts provision shop --host imap.example.test` in the credential operator shell. Supply login and password at the protected prompts. Use the same module with `replace-password shop`, `disable shop`, or `enable shop`. After re-enabling, confirm fresh authorization. Use the coordinated legacy import and cutover guide for upgrades. Back up the original Fernet key separately from PostgreSQL. [Credential quickstart](../specs/007-secure-credential-store/quickstart.md)

## Configuration and startup

| Process or capability | Settings to inject through protected configuration |
|---|---|
| Bot and worker | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_AUTHORIZED_USER_ID`. Use the same Telegram identity. |
| Optional bot conversation | `ESHOPI_LLM_ENABLED=true`, `OPENAI_API_KEY`, `OPENAI_MODEL`. Optional `ESHOPI_SYSTEM_PROMPT`. |
| Bot task management | `ESHOPI_TASKS_ENABLED=true`, the bot conversation/model settings, and `ESHOPI_DATABASE_URL` using the bot role. |
| Worker | `ESHOPI_DATABASE_URL` using the worker role. Email monitoring needs `ESHOPI_CREDENTIAL_KEY`. Reminders can run without the key or OpenAI. |
| AI classification | `ESHOPI_EMAIL_CLASSIFICATION_ENABLED=true` in both processes. Supply the Worker's own `OPENAI_API_KEY` and `OPENAI_MODEL`. Confirm separate authorization per monitor. |
| Database administration and credential operator | `ESHOPI_DATABASE_URL` appropriate to the operation. Use a migration/admin login for schema and grants and the operator login plus `ESHOPI_CREDENTIAL_KEY` for account provisioning. |
| Compose and database tests | `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` for local Compose. `ESHOPI_TEST_DATABASE_URL` for a disposable database ending in `_test`. |

From the repository root, install the pinned toolchain and synchronize dependencies. Inject the Compose settings and migration database URL as shown in the README. PostgreSQL 18 is published at `127.0.0.1:5433` and listens on `5432` inside the container.

```powershell
uv python install
uv sync --locked
docker compose --env-file .env.example up -d --wait db
uv run --locked alembic upgrade head
uv run --locked alembic current
```

For IMAP, classification, SMTP, or AI replies, create the dedicated roles and apply `docs/credential-store-grants.sql` as an administrator after migrations. Expect `0009_conversational_replies (head)`. Follow the two-stage credential cutover instructions for a legacy database with existing accounts. [README database setup](../README.md#start-postgresql-and-enable-task-management) · [Credential quickstart](../specs/007-secure-credential-store/quickstart.md) · [Reply quickstart](../specs/011-conversational-result-delivery/quickstart.md)

Feature 010 lets the authorized private Telegram user select a received INBOX message
by its scoped reference and request a grounded English or Polish draft. The Bot and
Worker opt in separately. The user grants and can revoke mailbox reply-AI permission.
With that grant active, explicit drafting and revision requests proceed directly.
Sending requires confirmation of the exact reviewed revision and current SMTP authority.
The existing SMTP status lookup reports the outcome. [Reply commands](../README.md#draft-a-reply-to-received-email)

On Windows, `scripts/setup-env.ps1` selects a role and either the `Local` or `E2E`
profile. Use `-Configure` to save protected settings, `-ValidateOnly` to check them, or
`-Start` to validate and start Bot or Worker. Load the Credential Operator profile by
omitting the action switch, then invoke the relevant provisioning command in that
terminal. The loader clears stale role settings before applying the selected profile.
The new Worker and Bot use the same OpenAI setting names with separate protected
values. [Windows setup](../README.md#set-up-and-launch-a-role-on-windows) ? [Launch validator](../scripts/validate-launch.py)

With settings already injected, the direct entry points are `uv run --locked python -m eshopi_agent.bot` and `uv run --locked python -m eshopi_agent.worker`. The VS Code **Eshopi Agent - Telegram** debug profile instead loads a workspace-local ignored environment file into the bot's process and uses the selected Python interpreter. Keep one poller per bot token. Use Ctrl+C to stop the terminal processes. [VS Code profile](../.vscode/launch.json) · [README](../README.md)

## Test evidence

### Automated coverage

The Quality workflow uses uv 0.13.15 and Python 3.13.18, verifies and installs the lock, runs Ruff lint and format checks and strict mypy, then runs the default suite and the PostgreSQL-marked suite against disposable PostgreSQL 18. The default suite can run without PostgreSQL or live service credentials. [QA setup](../README.md#development-setup) · [Workflow](../.github/workflows/quality.yml) · [Pytest configuration](../pyproject.toml)

| Area | Automated scenarios represented in the repository |
|---|---|
| Telegram and LLM | Private authorization, ignored updates, polling error recovery, fixed replies, in-memory context, provider failure, bounded requests, and structured proposal validation. [Telegram tests](../tests/test_telegram_bot.py) · [Conversation tests](../tests/test_conversation.py) · [OpenAI tests](../tests/test_openai_llm.py) |
| Task management | Strict inputs, explicit and conflicting cadence phrases, ambiguity, signed preview expiry and scope, replay, and durable mutations. [Task tools tests](../tests/test_task_tools.py) · [Confirmation tests](../tests/test_task_confirmation.py) · [Database tests](../tests/test_task_repository.py) |
| Scheduler | Interval and calendar recurrence including timezone transitions, concurrent claims, cancellation and authorization races, bounded backlog, stale claims, retry and restart recovery, and uncertain delivery. [Schedule tests](../tests/test_scheduling.py) · [Scheduler database tests](../tests/test_scheduled_repository.py) · [Execution tests](../tests/test_scheduled_execution.py) |
| IMAP and credentials | Read-only and bounded IMAP, sparse UIDs, UIDVALIDITY, cursor and batch durability, isolation between accounts, role denials, encryption and account binding, provisioning, migration and cutover, and recovery with a matching key. [IMAP tests](../tests/test_email_imap.py) · [Email database tests](../tests/test_email_monitor_repository.py) · [Credential tests](../tests/test_credential_crypto.py) · [Privilege tests](../tests/test_credential_permissions.py) |
| AI classification and startup | Content bounds, malformed and adversarial inputs, validated summaries, fixture labels, per-claim limits and pending work, stale grants, restart and uncertain submission, retention, alert rendering, and safe launcher diagnostics. [Classifier fixtures](../tests/test_email_classification_evaluation.py) · [Recovery tests](../tests/test_email_classification_recovery.py) · [Retention tests](../tests/test_email_classification_retention.py) · [Launch tests](../tests/test_launcher_validation.py) |

On the merged baseline, the default suite was rerun for this inventory and passed **184 tests** with **37 PostgreSQL tests deselected**. It emitted six Telegram-library `retry_after` deprecation warnings. The Feature 008 verification record reports **176 default and 37 PostgreSQL tests passed** before the launcher changes. PostgreSQL tests, the rest of the QA harness, CI results for the merge, and live services were not rerun or checked for this inventory. [Feature 008 verification](../specs/008-ai-email-classification/quickstart.md#verification-record)

### Recorded manual evidence

| Feature | Confirmed live checks | Pending or unverified |
|---|---|---|
| 002–003 Telegram and conversation | Feature 003 records follow-up context, context reset on restart, disabled acknowledgment, and invalid-config fallback. | Feature 002's dedicated real-bot smoke test remains pending in its own record. [Telegram record](../specs/002-telegram-communication/quickstart.md#verification-record) · [LLM results](../specs/003-llm-integration/quickstart.md#operator-reported-results) |
| 004 Task management | PostgreSQL in Docker, connection, migrations, tool-driven reminder creation, and the saved PostgreSQL row. | The original walkthrough leaves listing, all schedule types, restart persistence and negative confirmation/validation cases pending. Later feature records confirm selected lifecycle checks. [Feature 004 results](../specs/004-tool-calling-task-management/quickstart.md#operator-reported-results) |
| 005 Scheduler | Docker and migrations, recurring task authorization, independent worker, Telegram reminder, `delivered` in occurrence and attempt history, pause/delete, and no duplicates observed during the test. | Restart without replay, later-send suppression after pause, retained history after delete, daily/weekly/DST delivery, live concurrency, and simulated provider failures in a live deployment. [Feature 005 results](../specs/005-scheduler-background-worker/quickstart.md#verification-record) |
| 006 Email integration | Both accounts registered, new mail alerts received, no repeated notifications after the observed restart, new mail detected afterward, and scoped pause, resume and delete. | Live read-flag comparison, detailed confirmation behavior, verified suppression of baseline mail and exact alert content, and PostgreSQL delivery status evidence. [Feature 006 results](../specs/006-email-integration/quickstart.md#live-smoke-test-record) |
| 007 Credential store | Migrations and roles, encrypted password storage and monitoring, Telegram delivery, both bot permission probes denied, worker restart, and continued monitoring after replacing the password with the same value. | Replacement with a changed provider password, duplicates after the Feature 007 restart, incorrect/missing key handling live, isolated backup recovery, and legacy cutover drill. [Feature 007 results](../specs/007-secure-credential-store/quickstart.md#manual-smoke-tests) |
| 008 Classification | Fixture-based and database verification are recorded. | Live IMAP–model–Telegram classification and summary delivery and the configured-model accuracy and summary pilot remain pending. [Feature 008 results](../specs/008-ai-email-classification/quickstart.md#verification-record) |
| 009 SMTP sending | Authentication-only verification reported for both accounts. PostgreSQL confirms acceptance in both TLS modes, revocation before DATA, terminal cleanup and later IMAP cursor progress. | End-recipient receipt and exact content, live Telegram status and denial checks, and credential rotation walkthroughs. [Feature 009 results](../specs/009-smtp-email-sending/quickstart.md#verification-record) |
| 010 AI email replies | PostgreSQL recorded shop discovery, drafting, regeneration, and one SMTP-accepted reply with one DATA permit. The recipient confirmed receipt. | Thread headers, live authorization revocation, and the remaining walkthrough checks. [Feature 010 results](../specs/010-ai-email-reply-generation/quickstart.md#verification-record) |
| 011 Conversational email replies | Automated verification covers result delivery, scoped context, stale controls, and confirmed handoff. | Live Telegram interaction, provider results, recipient receipt and revocation. [Feature 011 walkthrough](../specs/011-conversational-result-delivery/quickstart.md) |

## Remaining limitations

- The service supports a single authorized Telegram user, private chat, and one long poller per token. There is no durable conversational memory or general task-edit command. The quality of natural-language interpretation depends on the configured model and the clarity of each message. [Bot runtime](../src/eshopi_agent/bot/runtime.py) · [Task quickstart](../specs/004-tool-calling-task-management/quickstart.md#natural-language-creation-limitation)
- The scheduler deliberately skips old slots and can skip new slots during open work. A missing provider acknowledgment can leave delivery unresolved with no automatic resend. There is no general execution-history UI or automated scheduler-history retention. The proposed 24-hour reliability trial has no confirmed result in the verification records. [Scheduler limitations](../specs/005-scheduler-background-worker/quickstart.md#remaining-limitations-and-technical-debt) · [MVP targets](product-vision.md#measurable-mvp-success-criteria)
- Email monitoring covers INBOX and password-based implicit-TLS IMAP. OAuth, other folders, aliases that resolve to the same mailbox through different endpoints or logins, and arbitrary MIME formats are outside the current support. Sparse UID ranges may take several scheduled checks. Database and key backup recovery still need a live drill. [Email limitations](../specs/006-email-integration/quickstart.md#remaining-limitations) · [Credential limitations](../specs/007-secure-credential-store/quickstart.md#operational-limitations)
- Classification and summaries may be inaccurate or withheld. Filters and fixture regressions cannot guarantee the quality or privacy of every production result. Classification throughput is intentionally bounded, and physical expiry cleanup requires a running worker. Provider costs and retention depend on deployment settings. [Classification quickstart](../specs/008-ai-email-classification/quickstart.md)
- The README's reminder-worker section says OpenAI settings are unnecessary, which applies to reminders and count-only monitoring. Classification requires the separate worker settings documented later in the README. The environment example is a placeholder list; the launchers and runtime settings above specify the complete configuration. [Environment example](../.env.example) · [README](../README.md)
