# eshopi-agent architecture

This document describes the current MVP and its application boundaries. The [product vision](product-vision.md) defines
product scope. The [ratified constitution](../.specify/memory/constitution.md) governs design
and delivery, and [AGENTS.md](../AGENTS.md) describes the repository workflow.

## 1. System context

One authorized user manages recurring tasks in Telegram. Feature 004 stores recurring reminder
definitions and their configured states. Its [feature specification](../specs/004-tool-calling-task-management/spec.md)
sets that delivery boundary. [Feature 005](../specs/005-scheduler-background-worker/spec.md)
adds a scheduler and background worker for authorized reminders. The planned email MVP
uses the same scheduling boundary for read-only inbox monitoring and later triage. Future business
responsibilities can register their own capabilities and authorization policies.

```mermaid
flowchart LR
    User["Authorized user"] <-->|"Instructions, results, notices"| Telegram["Telegram"]
    Telegram <-->|"Updates and responses"| App["eshopi-agent"]
    App <-->|"Read mailbox identifiers over IMAP"| Mail["Provisioned email accounts"]
    App <-->|"Approved input and structured proposals"| Model["OpenAI API"]
    App <-->|"Schedules, state, and history"| DB[("PostgreSQL")]
    Secrets["Protected deployment secrets"] -->|"Credentials at runtime"| App
```

## 2. Components and responsibilities

| Component | Responsibility |
|---|---|
| Telegram adapter | Receives updates and sends replies and notifications through python-telegram-bot. Maps transport data to application input and checks the configured user identity before accepting commands. |
| Task and conversation application | Coordinates instruction processing. Applies task lifecycle rules for create, list, pause, resume, and delete. Selects any conversation context needed for interpretation. |
| Authorization | Applies user policies and active grants to the actor, action, target, and scope. Returns an allow, deny, or approval-required decision and records the outcome. |
| Scheduler | Resolves schedules, advances due times, and coordinates occurrence identity and claims in PostgreSQL. Business operation details belong to the registered handler. |
| Background execution | Routes claimed work by task type, coordinates authorization and retry decisions, and records execution outcomes. Runs independently of Telegram polling. |
| Business handlers | Validate task-specific inputs, apply domain rules, and call approved adapters. Reminder delivery is the first scheduled handler. Future email triage supplies its own mailbox, classification, and reply-suggestion rules. |
| Learning and evaluation (future) | Reads authorized execution evidence and user feedback, analyzes failures, and proposes and evaluates changes. Activation and rollback follow human approval policies. |
| External adapters | Use IMAP for mailbox reads and the OpenAI SDK directly for interpretation, classification, and reply suggestions. Pydantic validates structured input and output at the application boundary. |
| Persistence | Uses SQLAlchemy for transactions and access to PostgreSQL. Alembic manages schema migrations. |

## 3. Module boundaries and dependencies

Use one Python codebase as a modular monolith. Business rules describe task lifecycle,
authorization, and triage outcomes in application terms. They have no dependency on Telegram
updates, model SDK types, ORM objects, or SQL. Application workflows call narrow interfaces
where they need storage, model interpretation, mailbox access, or notifications. Infrastructure
adapters implement those interfaces and translate provider data at the boundary. The runtime
entry points wire the modules together.

Keep task mutations and outbound effects behind application workflows so the Telegram process
and worker apply the same authorization rules. A shared scheduler needs a task identity,
registered type, schedule, and lifecycle state. The executor routes the occurrence by type.
Handlers own business-specific inputs, side effects, and provider details. The handler
registry starts with reminders in Feature 005. Register another type when its business
behavior and authorization are defined, without adding that domain's rules to the scheduler.

| Package | Owns |
|---|---|
| `eshopi_agent.bot` | Telegram polling, ingress authorization, conversation routing, command confirmation, and presentation. |
| `eshopi_agent.worker` | Scheduler loop, email workflows, and credential operator entry points. |
| `eshopi_agent.integrations` | OpenAI, IMAP, SMTP, shared Telegram identity, and Telegram result/notification delivery. |
| `eshopi_agent.persistence` | All application database access, transaction owners, and canonical ORM mappings, organized by capability. |
| `eshopi_agent.shared` | Provider-neutral values, configuration, and rules. |
| `eshopi_agent.prompt_ops`, `prompt_eval`, `prompt_improvement` | Prompt operator entry point, evaluation orchestration, and improvement orchestration. |

Both processes start independently. Alembic registers the domain mappings on one metadata registry.

Task types identify executable responsibilities, tools expose bounded application operations,
and skills describe reusable ways to perform work. Keep their registration and authorization
separate. Feature 005 uses an in-process handler registry and the existing tool infrastructure.
Introduce reusable skill registration and additional interfaces when a later feature needs
them. Keep the existing direct model SDK integration for use cases that need it.

## 4. User instruction processing

```mermaid
sequenceDiagram
    actor User
    participant App as Telegram and application
    participant LLM as OpenAI adapter
    participant DB as PostgreSQL
    User->>App: Send task instruction
    App->>LLM: Request at most one structured proposal
    LLM-->>App: Return one function call or no action
    alt Authorized read
        App->>DB: List the owner's saved reminders
        App-->>User: Report saved definitions
    else Valid mutation proposal
        App-->>User: Show the exact, signed preview
        User->>App: Reply directly with /confirm
        App->>App: Verify scope, expiry and single use
        App->>DB: Commit the change and receipt together
        App-->>User: Report the committed outcome
    else Clarification or denial
        App-->>User: Ask for details or show a safe result
    end
```

The fixed registry uses Pydantic schemas and separates read handlers from confirmed write
handlers. The executor receives the application policy and verified confirmation, independent of
Telegram, the model provider and task-specific storage. The initial implementation makes one
model request per eligible instruction. Confirmation uses the signed preview and never calls
the model. Previewing a change does not write task state. A transactional receipt keyed to the
original Telegram proposal makes confirmed changes idempotent across restarts and deletion.
The same dispatch boundary can register future integration handlers.

## 5. Scheduled email monitoring

1. The scheduler records a due occurrence. A worker claims it and checks the current
   task state, account generation, and authorization before reading the mailbox.
2. The worker resolves an account-specific secret. Its bounded IMAP subprocess uses verified
   TLS and a read-only INBOX session to enumerate identifiers. PostgreSQL commits the cursor
   and any pending notification batch in one transaction.
3. Before sending, the worker rechecks the grant, account generation and private destination,
   then commits a send intent for the exact batch. Acknowledgment settles the batch, attempt,
   and occurrence together. An unresolved send requires review before future alerts resume.
4. The bot manages aliases, schedules, confirmations and task status. It has no mailbox
   credentials or classification outcome access. Count-only monitors keep the original
   UID-only path. An explicitly confirmed classification grant permits bounded INBOX
   content reads and a stateless, no-tool model call.
5. In classification mode, commit selected message IDs with the cursor, then check the
   original grant and claim before each content read, model submission and Telegram send.
   The worker retains pending IDs across workload limits and restarts. An uncertain
   submission is held from replay. The model supplies a label and, when eligible, a
   validated paraphrase. The application supplies the fixed destination and alert format.
6. Preserve categories and deduplication records when summary text expires after 30 days.
   Worker maintenance clears expired text from the active database. Raw mail and raw
   provider responses remain outside application persistence.

### External integrations

Provider communication lives under [integrations](../src/eshopi_agent/integrations/).
The OpenAI adapters handle Responses API calls for text and tool proposals,
classification, reply drafting, and evaluation judging. Classification policy,
local reply rendering, and evaluation orchestration remain in application modules.

The IMAP and SMTP adapters own protocol handling and subprocess I/O. Their existing
`python -I -B -m eshopi_agent.worker.email_imap` and
`python -I -B -m eshopi_agent.worker.smtp_transport` commands still start the isolated
children. The Telegram delivery adapter sends scheduled and conversational results.
The Bot retains polling, authorization, and result presentation. The existing Bot,
Worker, and prompt evaluation launch configurations target the same entry points.

## 6. Persistence strategy

The [PostgreSQL operation inventory](database-operation-inventory.md) records
the actual SQL, transaction owners, and debugger breakpoints. The
[final architecture review](final-architecture-review.md) records the current
tree and remaining ownership gaps. The [manual E2E record](e2e-test-plan.md#final-architecture-refactor-e2e) records operator observations and unexecuted checks.

Use PostgreSQL as the source of truth for task definitions and schedules, run claims and
execution state, mailbox progress, classification and draft outcomes, notification outcomes,
user policies and grants, and relevant conversation context. Retain only the conversation
context needed for continuity. Keep it separate from task definitions and authorization so
conversation text cannot grant permission or become the authoritative source of task state.

Feature 005 materializes at most one open occurrence per task and advances the due cursor in the
same PostgreSQL transaction. Workers claim eligible rows with `FOR UPDATE SKIP LOCKED` and
short-lived tokens. A separate transaction rechecks the grant and records a fenced send intent.
Expired pre-send claims can be recovered. An unresolved send intent goes to review after expiry.
Provider calls run outside database transactions. For IMAP, PostgreSQL keeps immutable
normalized endpoints and protected exact usernames with a composite unique constraint.
A separate credential table stores authenticated Fernet password envelopes bound to the
integration, account, endpoint, and revision. The worker loads the corresponding password
after checking the authorized read scope. Password replacement uses a conditional revision
update and preserves authorization and mailbox progress.

Only the worker and credential operator receive the single external deployment key.
The bot uses a distinct database role and can lock and read only task-management account
metadata. The narrow locking function runs with a restricted non-login owner and preserves
the existing transaction ordering. The coordinated two-stage cutover preserves existing
account and scheduler state. Back up the key separately from PostgreSQL and verify that
the original key can decrypt an isolated restore. Encryption key rotation is deferred.

### Email accounts, credentials, and SMTP profiles

The [account store](../src/eshopi_agent/persistence/email/accounts.py) owns
operator transactions for provisioning, IMAP password replacement, and enable
or disable. The [SMTP profile store](../src/eshopi_agent/persistence/email/smtp_profiles.py)
locks and rechecks the expected account, profile, and credential state. Shared
password replacement writes both bindings and the profile revision together.
The [credential functions](../src/eshopi_agent/persistence/email/credentials.py)
use the supplied session and delegate encryption and decryption to the existing
[credential cipher](../src/eshopi_agent/worker/credential_crypto.py). Masked
prompts and IMAP/SMTP verification stay in the operator workflow. Verification
finishes before the profile write transaction begins. The Bot uses restricted
sender metadata through [sender persistence](../src/eshopi_agent/persistence/email/sender.py).

### Task commands and scheduled execution

The [task command store](../src/eshopi_agent/persistence/tasks/task_commands.py)
owns the transaction for confirmed task creation and changes. It inserts the
mutation receipt and applies the task and grant changes together. If the commit
outcome is uncertain, it rechecks the receipt with a separate session.

The [scheduled task store](../src/eshopi_agent/persistence/tasks/scheduling.py)
owns materialization, claim, dispatch intent, completion, and recovery transactions.
It advances `tasks.next_due_at` alongside occurrence materialization, leases work in a
separate transaction, and records the execution attempt before the Worker invokes
the handler. Completion checks the dispatch token before updating the occurrence
and attempt. Recovery settles expired dispatches under the existing locks. The
[scheduled row updates](../src/eshopi_agent/persistence/tasks/run_state.py) run
inside the caller's transaction.

### Conversation context and result notifications

The [conversation context store](../src/eshopi_agent/persistence/conversation/context.py)
accepts updates once per scoped receipt, saves focus against the current context
revision, and reads saved views by actor, chat, and bot. It deletes expired context
and views in bounded batches.

The [result notification store](../src/eshopi_agent/persistence/conversation/result_notifications.py)
registers notices in the transaction that creates the source operation, queues
delivery, or updates a recovery episode. Claiming eligible work also settles
expired dispatches. A separate transaction
[loads the authorized result](../src/eshopi_agent/persistence/conversation/result_sources.py),
then checks the notice lease and records dispatch intent with any saved view.
The Bot renders and sends through Telegram. The send runs after dispatch intent
commits. A final transaction checks the claim token, records the outcome, and
binds a verified Telegram message to its saved view.

### Skills and capability gaps

The [implemented skills registry](../src/eshopi_agent/bot/capabilities.py)
projects existing tool registrations and reply command declarations into one
catalog. It includes disabled and unconfigured actions and identifies applicable
approval requirements. Only executable tools are offered for operational dispatch.

After trusted private-chat ingress and higher-priority routing, eligible English
and Polish requests share the existing LLM function-selection call. The model
sees the complete in-process catalog and bounded vocabulary. Interpretation
does not read category hints from PostgreSQL. Existing workflows own
authorization, configuration checks and execution.

The model may suggest a missing capability. Application code validates the
proposal contract, registry conflicts and canonical ID, then presents a signed,
five-minute preview. The operator replies directly with `/confirm` only if the
category matches the request. Confirmation reuses the authenticated actor,
chat, bot and original delivery from the preview, revalidates the category and
records demand without another model call. A preview or confirmation authorizes
no business action. Logs use fixed outcomes without raw requests or model
arguments. The model can misunderstand a message and show a misleading preview.
Discard it by leaving it unconfirmed.

[Migration 0015](../alembic/versions/0015_semantic_gap_categories.py) preserves
0014 history and adds the scoped candidate reference and review table.

| Table | Responsibility |
| --- | --- |
| `capability_gap_observations` | Holds validated capability identifiers and labels, PostgreSQL timestamps and one digest per original delivery in its actor/chat/bot scope. Original reviewed rows have no candidate reference. |
| `capability_gap_categories` | Holds scoped candidate identities, pending/approved/rejected state, canonical review target and reviewer/time. A merge maps a pending source to an approved target without rewriting observations or introducing a separate state. |

The [gap store](../src/eshopi_agent/persistence/conversation/capability_gaps.py)
owns the short capture transaction. Candidate creation and the observation write
commit together, and replay leaves counts unchanged. Provider calls occur outside
this transaction. The deployment owner uses `python -m eshopi_agent.review_capabilities`
with explicit actor, chat and bot arguments to `list`, `approve`, `reject`
or `merge SOURCE TARGET`. Review uses a separate privileged transaction and
locks the source category. The Bot role can read categories and insert their
identity columns. Review decisions grant no execution authority.

`/skills` renders the registry and `/gaps` aggregates scoped reviewed
counts through canonical mappings. Both commands make zero LLM calls. New
categories are composed from bounded generic actions, objects and qualifiers.
A concept outside that vocabulary receives safe fallback without a write.
The [operator guide](../specs/016-skills-registry-capability-gaps/quickstart.md)
documents commands, read-only SQL and verification.

### Versioned workflow execution

[Migration 0016](../alembic/versions/0016_workflow_engine.py) adds scoped workflow
definitions, immutable revisions, schedule bindings, runs, step runs, and step
attempts. The protected owner importer validates declarative YAML before
publishing canonical JSON. The Worker loads the pinned revision from PostgreSQL.
Workflow registrations are versioned and remain separate from LLM tools.

The Bot handles signed manual starts and schedule changes. The scheduler reuses
task grants, due slots, and occurrences. A scheduled handoff commits one run and
its steps together with the occurrence's completed status. The Worker advances
one step from durable predecessor outputs and rechecks scope and authority before
protected operations. The email report uses count-only inventory, a generic
formatter, and the existing Telegram sender. The same engine runs non-email skills.

External calls occur outside write transactions, after durable intent. Recovery
uses a distinct fenced claim on the original attempt. It retries only on proved
non-application and within policy. An unresolved send requires review and holds
the still-current schedule generation. See the [transaction and state model](../specs/017-workflow-engine-foundation/data-model.md).

### Bot-side email reply requests and outbound queue

The [reply store](../src/eshopi_agent/persistence/email/reply_store.py) owns the
Bot-role transactions for scoped requests, draft changes, and feedback.
It delegates session-scoped queries and writes to
[reply requests](../src/eshopi_agent/persistence/email/reply_requests.py) and
returns structured outcomes. The [Bot reply messages](../src/eshopi_agent/bot/reply_messages.py)
render the existing command text.

The Bot verifies the signed confirmation of the exact approved message before
calling the [outbound queue](../src/eshopi_agent/persistence/email/outbound_queue.py).
The queue locks and checks the account, grants, and exact draft revision as
applicable. It commits the receipt, job, temporary payload, draft handoff, and
optional result notice together. A fresh scoped receipt lookup handles an
ambiguous commit.

### Worker-side outbound email

The [outbound execution store](../src/eshopi_agent/persistence/email/outbound_execution.py)
owns claim, preparation, durable DATA permit, settlement, and recovery
transactions. The [Worker service](../src/eshopi_agent/worker/outbound_email_service.py)
coordinates the SMTP adapter and invokes DATA only after the store verifies the
permit. Unknown post-permit outcomes remain uncertain. Terminal settlement
purges the temporary payload under the existing fence.

### Worker-side email reply execution

The [reply generation workflow](../src/eshopi_agent/worker/email_reply_service.py)
claims one operation, authorizes the mailbox read, and retrieves the context
outside the database transaction. It then records model dispatch and pins the
prompt before calling the provider. The
[reply execution store](../src/eshopi_agent/persistence/email/reply_execution.py)
rechecks the claim and authorization at each database stage and verifies the
exact regeneration revision under lock before publishing. Draft and operation
results commit together. The Bot reads the completed operation through the
existing notification queue. A lost result after durable dispatch is recorded
as unverified on recovery, so it cannot cause a second model call.

### Mailbox monitoring and synchronization

The [mailbox workflow](../src/eshopi_agent/worker/email_monitor.py) obtains an
authorized read permit from the scheduled store, then reads IMAP outside the
transaction. The store locks and reauthorizes the occurrence before passing the
snapshot to [monitoring persistence](../src/eshopi_agent/persistence/email/monitoring.py).
That transaction checks the cursor revision, UIDVALIDITY, and UID window before
advancing the cursor. It inserts the notification batch and stages any
classification rows in the same commit. A later delivery permit reads the
durable batch. Recovery and delivery holds use the existing claim and grant checks.

### Classification dispatch and recovery

The [classification workflow](../src/eshopi_agent/worker/email_classification.py)
uses an existing scheduled occurrence or a classification recovery lease.
The scheduled store owns the transactions, and the
[classification persistence module](../src/eshopi_agent/persistence/email/classification.py)
checks authorization, selects eligible work, and records the pinned prompt and
attempt token together before the model call. IMAP and model calls run outside
those transactions. Settlement rechecks the claim and attempt token before
recording the result or retry. Recovery treats abandoned submissions as
uncertain and keeps the existing summary retention limit.

### Prompt versions and evaluation evidence

The [prompt persistence package](../src/eshopi_agent/persistence/prompts/) owns
the SQLAlchemy mappings, prompt selection, evaluation runs, and activation history.
The operator and improvement workflows decide when to persist results. Evaluation
and comparison use plain prompt and report values. The store verifies the
deployment owner and checks the exact evaluation pair while holding the existing
capability lock. Activation or restore remains a separate explicit operator command.
Production Workers resolve and pin prompts in the existing dispatch transactions.

## 7. Authorization and security boundaries

- Bind Telegram access to the configured user's stable identity and permitted chat. Treat message
  text and email contents as untrusted data. A message or model result cannot alter policy.
- Validate structured model outputs against the allowed operations. Model proposals cannot supply
  trusted actor identity, grant authorization, or call external systems directly.
- Require explicit authorization for external actions, including mailbox reads, outside processing
  of email data, and notifications. Recurring work can rely on a persistent, scoped, revocable
  grant. Recheck the grant and action scope immediately before execution. Pause for human
  authorization if the grant is missing, ambiguous, or requires individual approval.
- Onboard credentials outside ordinary Telegram messages. Restrict access to the runtime
  components that need them and omit secrets from prompts, logs, source control, and CI output.
  Minimize content sent to the model or Telegram and use encrypted connections to external services.

## 8. Error handling and recovery

Distinguish validation and authorization failures from transient infrastructure errors. Report
denials, invalid proposals, and persistent integration failures with actionable context. Retry
only transient errors with bounded backoff. On restart, recover unfinished runs from durable
state. Use expiring claims or an equivalent recovery mechanism so abandoned work can resume,
and reject progress writes by workers that no longer own a claim.

A database transaction cannot confirm delivery by an external service. If a timeout leaves a
notification's outcome uncertain, verify delivery through available records or provider
capabilities before retrying. If verification is unavailable, record the uncertainty and
pause for human review. Recover only outstanding work after partial success. Link run history,
authorization decisions, and external outcomes with a shared identifier and record time,
initiating actor, operation, and result. Omit secrets and unnecessary message content.

### Execution evidence and future improvement

Feature 005 stores stable task and occurrence identifiers, the registered task type, scheduled
and attempt times, structured outcomes and failure reasons, and authorization references.
Keep that evidence accessible to authorized operators after a task is deleted. This gives
future evaluators comparable evidence across runs without requiring a task's original message
content or provider payload.

Future operational memory and feedback can reference those records. Keep feedback, reflection,
and evaluations separate from scheduling and execution state. An improvement workflow may read
authorized evidence, propose a versioned prompt, rule, or workflow change, and run offline
AI evaluations and regressions. Evaluate a candidate against the current version before any
approved activation. Record the version applied to a run when behavior versioning is introduced.

Application code enforces the approval policy for activation and rollback. Learning proposals
and feedback cannot grant execution authority. Retain the previous approved version and its
activation record so operators can restore it for future work while preserving historical
evidence. Feature 005 adds no feedback pipeline, version store, evaluation runtime, or
self-improvement engine.

## 9. Deployment architecture

Run Telegram polling and the scheduled worker as separate Python processes from the same
codebase. Start polling with `uv run --locked python -m eshopi_agent.bot` and the worker
with `uv run --locked python -m eshopi_agent.worker`. The
repository's Compose service supplies persistent local PostgreSQL. PostgreSQL
coordinates worker instances without a separate broker. Use uv for dependency management and
apply Alembic migrations before starting the processes. Inject runtime credentials through
protected settings.

GitHub Actions runs Ruff, Mypy, and Pytest. Cover business rules and critical workflows,
including restart recovery, duplicate work, uncertain external outcomes, and authorization
denials. Exercise database coordination against PostgreSQL as well as testing business rules
independently of infrastructure. Keep deployment and operations guidance aligned with the
implementation as the feature specifications are approved.

## 10. Open architectural decisions

| Decision | Open question |
|---|---|
| Hosting and Telegram ingress | Where will Compose run, and will Telegram updates arrive by polling or webhook? |
| Credential onboarding | Which mailbox provider and authentication method will be supported first, and how will secrets be provisioned and rotated? |
| Schedule semantics and worker recovery | Feature 005 defines policies for reminders. Later capabilities must review any additional schedule, recovery, or provider-specific requirements. |
| Mailbox progress | How will the integration detect and recover from a reset or change to mailbox message identifiers? |
| Privacy and retention | Which email fields may go to the model or Telegram, and how long should context, drafts, and history be retained? |
| Human oversight | Where will the user inspect and revoke grants, review uncertain triage results, and resolve deliveries that cannot be verified? |
| Database operations | What backup, restore, and operator alerting procedures will the first deployment need? |
| Learning and release governance | Which evidence may be reused, which regression and AI evaluation thresholds apply, and who can approve activation or rollback for each workflow? |

## Related document review

No conflicts with the constitution were found in the product vision or AGENTS.md. The vision
keeps LLM proposals separate from execution and limits external actions by authorization.
AGENTS.md preserves specification and plan approval, applicable checks, and human review
before merge. The open product decisions remain open in this design.

## One-time SMTP submission

The bot sends only the send preamble to the model. The application extracts the literal
body, compares the proposed fields with the request, and signs the complete sender and
message preview. Direct confirmation saves one scoped job and its temporary payload in the
same transaction as the original Telegram mutation receipt. Status lookup reads the
job's scope, timestamps and outcome using the restricted bot role.

The Credential Operator configures a trusted TLS endpoint and an approved From address.
Shared credentials use independent IMAP and SMTP envelopes. Explicit shared replacement
authenticates against both endpoints before updating both envelopes and the SMTP profile
under the account lock. Separate rotations apply to the selected protocol. Password-only
updates preserve the existing IMAP mailbox generation and cursor.

The worker claims one SMTP job per iteration alongside scheduled work. It checks the
current account, profile and credential revisions, opens an isolated TLS connection, and
requires positive replies for every approved recipient. A durable, fenced DATA permit
authorizes that connection to submit once. Before a permit, interrupted work can be
reclaimed while eligible. After the permit, a lost final response is recorded as
uncertain. Terminal settlement deletes the live message payload and retains sanitized
attempt history. The sender can inspect the status with the job reference.
