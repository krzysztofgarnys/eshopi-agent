# Implementation Plan — Workflow Engine Foundation

**Branch** — `017-workflow-engine-foundation`  
**Status** — Setup, Foundations and US1–US4 implemented. The project owner verified a clean locked installation. See the [release evidence](quickstart.md#release-evidence-and-human-review). The operator’s manual E2E session is recorded. T041 is PARTIAL.  
**Approved specification** — [Feature 017](spec.md)

## Summary

Import a bounded YAML definition, pin an immutable revision at admission, and execute its ordered steps in the existing Worker. Manual starts reuse Telegram's signed confirmation. Scheduled starts reuse the task cursor, due-slot policy, grant and occurrence claim. An atomic handoff creates a workflow run from a claimed occurrence. The engine executes that run one step at a time under a versioned skill contract. The email report and an independent non-email fixture use the same path.

## Technical context

| Area | Design |
| --- | --- |
| Runtime | Python 3.13, existing Bot and Worker processes, existing Telegram delivery adapter |
| Contract and import | Strict Pydantic models and one locked PyYAML import dependency with an application-restricted loader |
| Persistence | PostgreSQL, existing SQLAlchemy metadata and an additive Alembic revision after 0015 |
| Scheduling | Existing interval, daily and weekly calculations, claim and occurrence tables. One enabled schedule per scoped workflow. |
| Execution boundaries | One eligible step per workflow service turn. Existing transport time limit, retry window and session boundaries for notification. |
| Verification | Pure semantics tests, Telegram ingress tests, disposable PostgreSQL role and crash tests, plus a bounded live smoke test |

## Constitution check

- **Simplicity and boundaries.** Use the current scheduler for due-slot admission, one Worker service for progression, existing provider adapters and one reusable registry contract. Keep persistence in its owning modules and external I/O outside write transactions.
- **Security and oversight.** Reuse signed Telegram confirmations, runtime scope and scoped grant generations. Explicitly approve data access and resolved effect targets. No YAML field or model output grants authority. An unavailable approval stops the step without dispatch.
- **Reliability and evidence.** Fence every advancing mutation, persist safe outputs before progression, and verify uncertain commits before effects or retries. Use fixed safe result codes and protect business data in logs and history.
- **Review and testing.** The owner approved the specification. This plan has no open constitution exception. The owner approved the plan and task breakdown. The read-only analysis and design remediation precede implementation. Human review precedes merge.

## Execution and affected components

| Component | Planned change |
| --- | --- |
| Workflow contract, import and registry | Add provider-neutral contracts and a deterministic engine under `eshopi_agent.workflows`. Share registry descriptors between the protected importer, Bot projection and Worker. Only the Worker binds execution handlers. |
| Bot ingress and task management | Route exact workflow commands and a dedicated signed confirmation operation. Reuse trusted origin and reply checks. Separate authentication of the workflow preview from receipt consumption. Insert the existing mutation receipt and workflow run in the same commit for manual admission. A valid same-scope replay returns the matching run; an unverified admission never implies a queued run. Keep workflow types out of legacy task list, selection and mutation routes. |
| Task scheduling persistence | Add schedule-only `workflow` task and `run_workflow` grant variants with no reminder or email payload. Reuse `due_slots`, missed-slot audit, occurrence uniqueness and claim. Under existing task → grant → occurrence locks, validate binding, grant generation, scope, due eligibility and active run guard. Validate current Worker actor/bot and the full binding/grant scope before any workflow cursor or missed-slot mutation and before leasing. Pause, grant revocation and rebind cancel obsolete pre-handoff occurrences and clear their claims in the same transaction as the grant and cursor change. Insert exactly one run keyed by occurrence and mark occurrence `completed / workflow_enqueued` in the same commit. This status acknowledges handoff only. |
| Worker runtime | Branch claimed workflow occurrences to the internal handoff before existing one-effect permit. Give the workflow runner one bounded turn in the existing poll loop, leaving existing reminder, monitoring and other handler routes intact. Skip new claims during shutdown and settle unfinished claims according to durable state. |
| Workflow persistence | Own definitions, pinned bindings, run admission helpers, step claims, authorization and durable effect intents, output validation checkpoints, and fenced results. Use the caller's session for admission or authorization reads that belong to an existing atomic operation. |
| Business adapters | Reuse a scope-filtered account/monitor inventory projection from existing inventory logic, a pure generic counts formatter, and `TelegramDelivery.send`. Never pass account aliases, hosts or email content into the report payload. Use a test-only non-email fixture with the same formatter and notification adapter to verify isolation. |
| Deployment | Owner imports definitions via the protected operator entry point. Grant roles only the table/column access their operations need. Stop old Bot and Worker before admitting workflow schedule rows, then migrate and start both upgraded processes. Preserve supported legacy rows. |

Per-schedule concurrency follows the existing no-burst policy. Guard active runs under the task lock in both materialization and handoff, with a unique active-run constraint as a backstop. Completion of a scheduled occurrence does not unblock a second workflow run while the first is active. For an expired or uncertain external dispatch, move ownership to a distinct recovery token and reconcile the existing attempt before terminal review. That token permits only evidence checks and a fenced outcome write. If the effect remains unresolved, hold the still-current schedule grant generation atomically with review-required state. An explicitly reauthorized schedule affects future slots and leaves the unresolved run visible. See the [data model and state machine](data-model.md).

## Phase 0 and Phase 1 outputs

- [Research and decisions](research.md)
- [Data model, state machines and transaction ownership](data-model.md)
- [Versioned skill and YAML contract, with proposed examples](contracts/workflow-definition.md)
- [Telegram, operator and authorization contract](contracts/operator-workflows.md)
- [Verification strategy and smoke walkthrough](quickstart.md)

**Post-design gate.** Role separation, transaction ownership, authoritative scope, retry classification, and restart boundaries are defined. No task breakdown or source implementation is part of this stage.
