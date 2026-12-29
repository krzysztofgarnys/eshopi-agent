# eshopi-agent product vision

## Vision

eshopi-agent is an extensible, self-improving virtual employee that users direct through
natural-language conversations in Telegram. A user can assign a recurring responsibility,
authorize its scope, and have it carried out while they are offline. The same application
can take on responsibilities across business domains as the required task types, tools,
and skills are registered and authorized. Recurring monitoring for multiple email accounts
proves the mailbox integration. AI triage and reply suggestions are later capabilities.

## Target user and goals

The initial user is a solo online seller or small-shop operator who manages their own inbox and
already uses Telegram. The MVP serves one authorized user.

- Reduce routine inbox review by surfacing important messages and suggesting replies.
- Let the user manage recurring work in plain language and see what ran or needs attention.
- Keep the user in control of which external actions the agent may take and what information
  leaves the mailbox.

## Core workflows

1. **Connect email.** The operator securely connects named email accounts outside ordinary Telegram
   messages. Credentials are stored securely with restricted access and kept out of LLM prompts,
   logs, and source control. The user explicitly authorizes each monitor to read the inbox
   and send count-only Telegram notifications.
2. **Manage recurring work.** The user asks in Telegram to create, list, pause, resume, or delete
   a task. The LLM interprets the request. The application validates the proposed operation and
   persists any change. If the task or requested change is unclear, the agent asks the user
   before changing it.
3. **Monitor email.** The application checks authorized inboxes on schedule without an active
   conversation. It preserves mailbox progress and sends count-only notices for new arrivals.
   The user can separately authorize AI classification and short summaries of important mail
   or mail requiring a response. Reply suggestions remain a future capability.
4. **Review and recover.** The user can see basic execution history and errors. The application
   retains task configuration and execution state across restarts. It retries transient failures
   without duplicating effects and surfaces unresolved errors. If an external action has an
   uncertain outcome, the application verifies the outcome before retrying or pauses for human
   review when verification is unavailable.

## MVP scope and responsibility boundaries

| Area | MVP scope |
|---|---|
| Conversation | One authorized Telegram user. Natural-language interpretation of task instructions. |
| Recurring tasks | Create, list, pause, resume, and delete. Persist configuration and execution state. Run on schedule across restarts. |
| Email | Read-only monitoring of multiple securely connected inboxes, count-only alerts, and separately authorized AI classification with limited summaries. |
| Oversight | Explicit authorization for external actions, secure credential onboarding, and basic execution history and error reporting. |

The **LLM** interprets instructions. The **application**
controls scheduling, persistence, execution, and authorization. It treats incoming messages and
model outputs as untrusted input. Email content cannot change user policy or grant permission.

The application checks the action, target, and scope against current permissions immediately
before execution. The user may grant persistent, scoped, revocable authorization for recurring
work. Actions covered by an active grant need no individual approval. The application pauses
when authorization is absent or ambiguous, or when the policy requires individual approval.
History links the initiating actor, authorization decision, task run, and outcome by a shared
identifier and omits secrets and unnecessary message content.

## Long-term capabilities

The agent should autonomously discover unmet capabilities from clear requests across languages, group equivalent needs, and surface demand for human review. The operator decides which categories to accept, merge or reject. Implementing a capability and granting it permission remain separate human-governed changes.

Feature 016 delivers discovery for English and Polish within a bounded safe
vocabulary of actions, objects and qualifiers. The operator can review and
aggregate demand for new combinations. Requests that cannot be represented
safely receive clarification or fallback without a saved candidate.


The virtual employee should build persistent operational memory from execution outcomes,
approved workflow changes, and user feedback. Operators should be able to tell what ran,
what outcome was observed, which behavior version applied, and whether the user corrected
or accepted the result. Retention and access should reflect the sensitivity of the evidence.

The application should support controlled improvement loops. It can reflect on failures
and feedback, propose changes to prompts, rules, or workflows, and evaluate candidates
against recorded outcomes, AI evaluations, and regression cases. Prompts, rules, and
workflows should be versioned so a candidate can be compared with the active version.

Human approval policies govern which changes may be activated and who may authorize them.
Changes that affect permissions still require explicit user authorization. An approved
version can be rolled back for future executions while preserving the audit trail and past
outcomes. Rollback of behavior cannot undo an external action that already took effect.

## Outside the MVP

- Allegro integration and inventory monitoring.
- Automatic email replies, even with user authorization. Authorized automatic replies are a
  future capability.
- Additional external integrations and provider-specific OAuth onboarding.
- An administration dashboard and multi-tenant support.
- Persistent operational memory beyond the execution records needed for the MVP,
  feedback collection, versioned behavior, and the controlled improvement system.

## Measurable MVP success criteria

These are proposed validation targets for the first release. Feature specifications will define
the test scenarios and operating conditions.

| Outcome | Proposed measure |
|---|---|
| Manage tasks in Telegram | The authorized user completes all five task operations in a scripted walkthrough using natural language. The resulting task list and state match the requests. |
| Run reliably without an active chat | In a 24-hour trial with 24 hourly runs and a controlled restart between scheduled runs, all 24 runs are recorded within five minutes of their scheduled times. No duplicate external effects occur, including when a run is retried in a recovery test. |
| Monitor multiple inboxes | In the two-account smoke test, report only mail added after each baseline, keep pause and resume scoped to the selected account, and deliver no duplicate count alerts on restart. |
| Preserve user control and secrets | In authorization tests, all attempts from an unauthorized user or outside an active grant are blocked. No email replies are sent. In the onboarding walkthrough, test credentials never appear in Telegram messages, LLM prompts, logs, or repository files. |
| Make outcomes traceable | Every run in the trial has a timestamped history record linked to its task. Simulated unresolved failures show an error and enough context for the user to decide how to recover. |

## Open product decisions

- **Mailbox support and onboarding:** Which email provider to support first and what secure setup
  experience to offer the user.
- **Scheduling during downtime:** Which schedule expressions and time zones to support and whether
  to catch up or skip runs missed while the service is offline.
- **Triage policy:** How the user defines importance and spam, and when uncertain classifications
  should be brought to their attention.
- **Notification and reply privacy:** How much email content may appear in Telegram, where
  suggestions are reviewed, and how long history and suggestions are retained.
- **Authorization management:** How the user inspects, changes, and revokes existing grants.
- **Pilot validation:** Confirm the proposed targets, sample size, and test conditions with the
  initial user before treating the measures as release criteria.
- **Improvement governance:** Define what evidence can be retained or reused, which AI
  evaluations are required per responsibility, and who can approve activation or rollback.
