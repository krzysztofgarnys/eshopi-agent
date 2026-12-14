# eshopi-agent architecture

This document describes the MVP architecture, including components planned for later increments. The [product vision](product-vision.md) defines
product scope. The [ratified constitution](../.specify/memory/constitution.md) governs design
and delivery, and [AGENTS.md](../AGENTS.md) describes the repository workflow.

## 1. System context

One authorized user manages recurring tasks in Telegram. Feature 004 stores recurring reminder
definitions and their configured states. Its [feature specification](../specs/004-tool-calling-task-management/spec.md)
sets that delivery boundary. The planned email MVP runs scheduled triage for one account and
prepares reply suggestions for review. Feature 004 has no scheduler, email integration, reminder
delivery, or persistent conversation history.

```mermaid
flowchart LR
    User["Authorized user"] <-->|"Instructions, results, notices"| Telegram["Telegram"]
    Telegram <-->|"Updates and responses"| App["eshopi-agent"]
    App <-->|"Read mail over IMAP"| Mail["One email account"]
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
| Scheduler and worker | Discover due work in PostgreSQL, claim it, and invoke application workflows. Record run progress and recover interrupted work. |
| Email triage application | Orchestrates reading new mail, classification, suggested replies, and authorized notifications. Applies user policies and records per-message outcomes. |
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
and worker apply the same rules. Introduce interfaces for the current integrations as needed.
Use the OpenAI SDK directly, without an agent framework, tool execution loop, or model access to
the application database.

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

1. The scheduler records a run for a due occurrence. A worker claims it and checks the current
   task state and authorization before reading the mailbox.
2. The IMAP adapter retrieves approved mailbox data. The application uses durable mailbox
   progress and per-message tracking to avoid reprocessing completed work after a restart.
3. The application sends policy and the minimum necessary email content to the approved model
   service. The model returns a structured classification and, where applicable, a proposed
   reply. The application validates the result and applies the user's rules to select an outcome.
4. The application ignores spam, stores eligible draft replies, and dispatches important-message
   notifications only after rechecking authorization for the destination and content scope.
5. The worker persists outcomes and updates mailbox progress. Pending or unresolved items stay
   recoverable when a run ends partially. There is no email send path in the MVP.

## 6. Persistence strategy

Use PostgreSQL as the source of truth for task definitions and schedules, run claims and
execution state, mailbox progress, classification and draft outcomes, notification outcomes,
user policies and grants, and relevant conversation context. Retain only the conversation
context needed for continuity. Keep it separate from task definitions and authorization so
conversation text cannot grant permission or become the authoritative source of task state.

Use transactions to record due occurrences and advance schedules consistently. Enforce a unique
identity for each scheduled occurrence and use atomic claims so workers cannot acquire the same
available run simultaneously. Record the intent and result of each external notification using
a stable identity linked to the message and action. Use short transactions around durable state
changes and keep external requests outside those transactions. Store credential references with
integration configuration and keep actual secrets in protected deployment storage.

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

## 9. Deployment architecture

Assume one Docker Compose deployment with a Telegram process, a background scheduler and worker
process, and persistent PostgreSQL storage. The two Python entry points use the same codebase
and image. PostgreSQL supplies durable coordination without a separate broker. Use uv for
dependency management and Alembic for a migration step before starting the application processes.
Inject runtime credentials separately from source code and container images.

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
| Schedule semantics | Which expressions and time zones are supported, and what happens to occurrences missed during downtime? |
| Worker recovery | How long should claims last, how will active runs renew them, and what retry limits suit the MVP? |
| Mailbox progress | How will the integration detect and recover from a reset or change to mailbox message identifiers? |
| Privacy and retention | Which email fields may go to the model or Telegram, and how long should context, drafts, and history be retained? |
| Human oversight | Where will the user inspect and revoke grants, review uncertain triage results, and resolve deliveries that cannot be verified? |
| Database operations | What backup, restore, and operator alerting procedures will the first deployment need? |

## Related document review

No conflicts with the constitution were found in the product vision or AGENTS.md. The vision
keeps LLM proposals separate from execution and limits external actions by authorization.
AGENTS.md preserves specification and plan approval, applicable checks, and human review
before merge. The open product decisions remain open in this design.
