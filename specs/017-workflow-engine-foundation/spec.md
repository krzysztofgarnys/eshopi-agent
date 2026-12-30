# Feature Specification: Workflow Engine Foundation

**Feature Branch**: `017-workflow-engine-foundation`

**Created**: 2026-12-29

**Status**: Setup, Foundations and US1–US4 implemented. The project owner verified a clean locked installation. Automated release verification passed. The operator’s manual E2E results are recorded. T041 is PARTIAL.

**Input**: Import, version and run declarative workflows composed of registered business skills. Validate the generic engine with a Daily Email Monitoring Report.

The specification was drafted from the main checkout. The approved specification and design now reside on the Feature 017 branch.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Import and version a workflow (Priority: P1)

As an authorized operator, I can import a hand-authored YAML definition, inspect the saved
workflow and revision, and update it by importing another revision so planned and past work
remain distinguishable.

**Why this priority.** The same reviewed definition must be available to the Bot and Worker
without requiring access to the operator's source file.

**Independent Test.** Import two revisions, remove the source files, and verify that both
persist with stable identities. Attempt an invalid import between the two valid imports.

**Acceptance Scenarios**

1. **Given** a valid YAML definition with registered skills and references to earlier outputs,
   **when** the operator imports it, **then** the system validates it and saves a revision that
   is available after restart without the source file.
2. **Given** a saved revision, **when** the operator imports a valid change, **then** the
   previous revision and its execution history remain unchanged. A started run keeps its
   original revision. A schedule uses the revision selected when it was authorized until the
   operator explicitly changes that binding.
3. **Given** a malformed definition, an unknown skill, an invalid reference, an unsupported
   control flow or an executable YAML construct, **when** it is imported, **then** the system
   returns an actionable, safe validation error and leaves existing revisions unchanged.

---

### User Story 2 - Start and inspect a sequential run from Telegram (Priority: P1)

As the authorized Telegram operator, I can list my workflows, start a selected workflow,
and inspect its execution status so I can tell what ran and what needs attention.

**Why this priority.** Manual execution proves the generic execution contract and makes each
run observable before recurring use.

**Independent Test.** Import a definition with two registered fixture skills, where the second
consumes a structured field produced by the first. Start it in Telegram and inspect its run
and step status after removing the YAML.

**Acceptance Scenarios**

1. **Given** an authorized private chat and an available workflow, **when** the operator lists
   and starts it using Telegram commands, **then** the list identifies the workflow and
   available revision, and the accepted start returns a run reference. Status inspection
   identifies the trigger, pinned revision, run outcome and step progress.
2. **Given** a successfully completed first step, **when** the next step becomes eligible,
   **then** it receives the validated structured values declared as its inputs and runs in
   definition order. A failed or invalid output does not start a later step.
3. **Given** a replay of the same trusted Telegram start delivery or an out-of-scope
   request to list, start or inspect a run, **when** the request is processed, **then**
   an authenticated replay can retrieve the existing run reference without creating a second
   run, and the denied request discloses no protected workflow or run data.

---

### User Story 3 - Run the daily report without an active chat (Priority: P1)

As the operator, I can authorize a daily email monitoring report and have the Worker produce
it from registered account inventory, monitor inventory and notification skills.

**Why this priority.** It validates scheduled execution, structured handoffs and authorized
delivery using existing business capabilities.

**Independent Test.** Configure synthetic accounts and monitors with known states, import the
report definition, authorize the schedule and private destination, and advance to its due
occurrence with no live chat interaction.

**Acceptance Scenarios**

1. **Given** the imported report definition and a valid daily schedule and grant,
   **when** the occurrence is due, **then** the Worker runs the ordered inventory and
   notification steps from the persisted revision. The operator receives one report
   reflecting the fixture's account and monitor status counts. The report excludes raw
   messages, credentials, addresses and message bodies.
2. **Given** duplicate processing of the same schedule slot by two Workers,
   **when** the work is claimed, **then** they share a single logical occurrence and run.
   The report is delivered at most once in the success fixture.
3. **Given** revoked access or a resolved notification target outside the current grant,
   **when** the Worker checks the affected step, **then** it blocks that step before the
   side effect and exposes the blocked state in history.
4. **Given** a second YAML workflow composed of registered non-email fixture skills,
   **when** it is imported and run, **then** it uses the same validation, execution, data
   passing and history mechanisms without changes to engine behavior or an email dependency.

---

### User Story 4 - Recover interrupted runs safely (Priority: P1)

As the operator, I can see what completed, which steps are eligible to retry and which runs
need intervention, so recovery does not repeat completed work or uncertain external actions.

**Why this priority.** Restart and provider failures must be safe from the first scheduled run.

**Independent Test.** Interrupt a run after the first step succeeds, inject a proved retryable
failure before an external effect, and separately inject a timeout where delivery may have
occurred.

**Acceptance Scenarios**

1. **Given** a completed step with durable output, **when** the Worker restarts, **then**
   it resumes eligible unfinished work with that same output. It does not repeat the
   completed step or change the workflow revision.
2. **Given** a transient failure with evidence that the effect did not happen,
   **when** the retry is due and still authorized, **then** the Worker retries within
   the existing policy under the same logical step identity. A permanent failure or
   exhausted budget ends the step and stops progression.
3. **Given** an interrupted step that may already have caused an external effect,
   **when** the Worker recovers, **then** it verifies the outcome where possible.
   If verification cannot establish the outcome, the run requires human review after bounded reconciliation and
   neither the uncertain step nor downstream steps execute automatically.
4. **Given** a claimant that has lost ownership or a late result from an earlier attempt,
   **when** it tries to finalize a step, **then** it cannot replace the current outcome
   or initiate another external attempt.

### Edge Cases

- An empty or over-limit step sequence, missing, forward, self, circular or incompatible output reference, duplicate step ID,
  missing required argument or unsupported format version is invalid for import.
- Custom tags, expressions, templates that evaluate code, arbitrary file or network reads,
  and control flow outside the supported definition format are rejected. Literal text and
  structured values remain data throughout execution.
- A skill that becomes unavailable or incompatible after import, or an output that fails
  runtime validation, stops the affected run with a safe reason before downstream execution.
- Scheduled downtime, late slots and daylight-saving transitions use the existing scheduling
  policy. Recovery of a run that already started is distinct from deciding whether a new
  occurrence should start. An unresolved send follows the existing hold policy where applicable.
- A fresh authorized manual start is a distinct request, even with identical arguments.
  Replayed deliveries and retries of an existing request retain the original run identity.

### Regression Scenarios

| Area | Verify |
| --- | --- |
| Bot routing | Existing task listing and confirmation, email listing and reply flows, and Feature 016 skill and gap commands retain their existing behavior. Workflow list and status are read-only and use no model. |
| Scheduler and Worker | Existing reminders and monitor tasks still materialize, claim, respect grants, and recover with their existing timing and duplicate-delivery safeguards. |
| Provider outcomes | Existing notification, email monitoring, and confirmed outbound operations retain their error, dispatch and uncertainty behavior. Workflow steps cannot bypass a domain adapter's authorization or recovery policy. |
| Data and scope | Legacy tasks and their history remain readable. Cross-actor, cross-chat and cross-bot fixtures cannot disclose or execute each other's workflows. Revocation between steps blocks the next affected action. |
| Versioning and contention | A new import does not alter a queued or running revision, and two concurrent attempts to start the same manual delivery or scheduled slot produce one run. |

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: An authorized operator MUST be able to import manually prepared YAML containing a
  format version, workflow identity and display metadata, 1–32 ordered steps with unique identities,
  registered skill identifiers, and input arguments expressed as structured literals or references
  to earlier step outputs. The format MUST permit future additive evolution through explicit
  versioning.
- **FR-002**: The application MUST validate definition structure, ordering, reference paths,
  skill availability and declared input/output compatibility before saving. It MUST reject
  malformed or unsupported definitions without an executable revision. It MUST validate the
  persisted definition and applicable skill contracts before execution and validate resolved
  arguments and outputs at the relevant step boundary.
- **FR-003**: The application MUST store validated definitions as immutable revisions in PostgreSQL.
  Each accepted run MUST identify its exact persisted revision. Imports MUST preserve prior
  revisions and runs. The Worker MUST execute using the persisted definition and MUST continue
  to work after the YAML source is moved or removed.
- **FR-004**: The system MUST provide authorized private Telegram commands to list available
  workflows, submit a manual start, and inspect a run or its execution history by an unambiguous
  reference. These operations MUST be deterministic and MUST distinguish accepted work from
  completed work or an unavailable status.
- **FR-005**: The existing scheduler and Worker MUST support scheduled workflow execution
  using the established schedule, time zone and missed-slot policy. An authorized operator
  MUST be able to configure, enable and disable a workflow schedule under existing policy.
  Each enabled schedule MUST identify the revision it runs and remain bound to that revision until explicitly
  rebound. Import alone MUST NOT enable a schedule or grant authority. The scheduler MUST
  verify scope before changing cursor or occurrence state. Pause, grant revocation and
  rebind MUST settle obsolete unhanded-off occurrences in the same transaction as the
  binding change.
- **FR-006**: One common skill execution contract MUST identify the registered skill,
  structured inputs and outputs, execution scope, and outcomes needed for authorization and
  recovery. The engine MUST execute only explicitly registered compatible skills and MUST
  pass only the declared values from earlier completed steps. It MUST execute steps sequentially
  and deterministically from the pinned definition and persisted results, without model
  interpretation, domain-specific branches, or evaluating arbitrary code.
- **FR-007**: Workflow adapters MUST reuse existing domain capabilities and enforce their
  existing authorization, approval, validation and provider outcome rules. Registering another
  compatible skill MUST NOT require changes to the engine's execution rules. A registry
  listing or capability gap MUST NOT by itself make a skill executable.
- **FR-008**: The system MUST restrict import, management, start, status and execution to the
  appropriate authorized identities and scopes. It MUST obtain actor, chat and bot scope from
  trusted application context and recheck current authority against the resolved action and
  target immediately before an external action and each retry. A definition, step output
  or run start MUST NOT elevate privilege or bypass an existing approval requirement. A step
  requiring separate approval with no applicable existing approval MUST stop for operator
  attention without dispatching.
- **FR-009**: The system MUST persist run and step state, including in-progress work, completed
  output needed for later work, attempt count, safe error or hold reason, and outcome.
  Operator-visible history MUST identify the trigger, workflow revision and run, and show
  ordered step progress. Logs MUST correlate run, step, actor, time, authorization and result
  without credentials, raw provider errors or unnecessary business data.
- **FR-010**: A trusted manual delivery and a scheduled occurrence MUST each have stable
  run identities. Authenticate a manual replay before returning an existing run reference.
  An ambiguous admission MUST be verified from durable evidence before reporting success.
  Concurrency, replay and restart MUST NOT create duplicate runs or repeat
  a durably completed step. Expired ownership MUST prevent stale Workers from dispatching
  or finalizing a step. A downstream step MUST NOT start until required outputs have been
  validated and durably recorded.
- **FR-011**: The system MUST bound retries and only retry transient failures that are
  verifiably safe to retry. It MUST honor applicable provider delays, recheck authorization
  and record exhaustion. External side effects MUST follow established dispatch safeguards,
  including durable intent before submission and execution outside the state transaction.
  A possibly applied effect MUST be verified before an automatic resend. An unresolved effect
  MUST be surfaced for review with no automatic resend or downstream progression.
  Verification of non-application MUST rule out later application of the original attempt.
  Recovery MUST hold separate fenced ownership before reconciling an expired dispatch.
- **FR-012**: The Daily Email Monitoring Report MUST use the same import format, registered
  skills, execution, persistence and recovery as other workflows. The report MUST reuse
  existing account-listing, monitor-listing and notification functionality through adapters
  as needed. Its fixture MUST demonstrate structured handoff, scheduled delivery and
  least-privilege reporting. The engine MUST NOT depend on email services to execute a workflow.
- **FR-013**: The feature MUST reuse the existing Bot, Worker, PostgreSQL and scheduling
  deployment, preserve the current role boundaries and leave unrelated behavior intact.
  It MUST NOT add LLM-generated definitions, conditional branches, loops, parallel steps,
  in-workflow approval steps, event triggers, dynamic skill generation or new services.

### Key Entities *(include if feature involves data)*

- **Workflow definition and revision** — A scoped workflow identity and immutable valid
  definition at a particular revision, including the definition format version.
- **Step definition and output reference** — A named operation with a registered skill and
  structured inputs, some of which refer to fields from earlier steps in that run.
- **Registered skill** — An explicitly available business capability with agreed inputs,
  outputs, authorization and outcome semantics.
- **Workflow trigger and authorization** — A manual request or a recurring occurrence under
  current user-defined permissions, carrying the trusted execution scope.
- **Workflow run, step execution and attempt** — A run pinned to one revision, its ordered
  progress, validated results and safe attempt evidence.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In an import matrix, two valid revisions remain distinguishable after restart
  with the source files removed. All invalid fixtures for syntax, unavailable skills,
  incompatible references and executable content produce zero saved executable revisions
  and leave any existing valid revision unchanged.
- **SC-002**: A manual start returns one run reference. The two-step fixture produces two
  successful steps in declared order, and the second uses exactly the field values returned
  by the first. Replayed starts produce zero additional runs. A new valid delivery starts a
  separate run.
- **SC-003**: For a daily scheduled test slot, two competing Workers produce one logical
  run and one confirmed report. Its totals match the seeded account and monitor states.
  A downtime fixture produces no catch-up burst, and the next eligible occurrence follows
  the existing policy.
- **SC-004**: Across restart and failure fixtures, a completed step executes zero additional
  times, a proved transient failure retries within its bound, a permanent or exhausted
  failure stops progression, and an unverifiable external outcome causes zero resends.
- **SC-005**: The denial matrix for unauthorized identity, scope mismatch, stale claim and
  revoked or missing grants produces zero unauthorized external calls and zero disclosures of
  protected run data.
- **SC-006**: The Daily Email Monitoring Report and the non-email fixture both use the same
  definition and execution contract. The non-email workflow runs without email configuration
  and without a change to the engine or scheduler. Existing task, delivery and Skills Registry
  regression scenarios pass.

See the [release evidence and human review record](quickstart.md#release-evidence-and-human-review) for the automated coverage of SC-001–006 and the open live walkthrough.

## Assumptions

- The initial operator model remains the currently authorized Telegram actor in a private chat.
  Import and schedule configuration use an authorized operator surface. Exact command
  syntax and the YAML field schema will be defined during planning.
- The reference report is an inventory and monitor-state summary of preconfigured accounts.
  It introduces no mailbox poll or new report-specific mailbox permission. Its fixture uses
  synthetic accounts and existing scoped Telegram notification permissions.
- Scheduled runs inherit the [existing reminder schedule semantics](../005-scheduler-background-worker/spec.md#assumptions), including
  the latest eligible missed-slot policy, time-zone handling and no catch-up burst. Notification
  retries inherit the existing delivery bounds. Other registered skills must define bounded
  safe retry behavior before they are eligible for automatic retry.
- Confirmation or grant management stays at existing authorization boundaries. This feature
  includes inspection of blocked or uncertain runs through status/history. A new generic
  in-workflow approval, forced retry or recovery console is outside this scope.
- The baseline is the [product vision](../../docs/product-vision.md),
  [current architecture](../../docs/architecture.md),
  [scheduled execution contract](../005-scheduler-background-worker/contracts/scheduled-reminders.md),
  and [Skills Registry contract](../016-skills-registry-capability-gaps/contracts/telegram-capabilities.md).
  The Bot's current skill catalog is an inventory and the Worker already has a registered
  task dispatch boundary. Workflow execution adds a common contract without granting
  executable status to every catalog entry.
