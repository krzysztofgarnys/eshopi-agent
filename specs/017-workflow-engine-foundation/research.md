# Research and design decisions — Feature 017

## Reuse the scheduler for admission

**Decision.** Reuse the existing task, grant, due-slot, occurrence and claim mechanisms. Add a schedule-only task variant and one atomic handoff into workflow state. Execute steps in a bounded service turn in the same Worker loop.

**Rationale.** The scheduler already advances the cursor with occurrence insertion and records missed slots. Its current dispatch path owns one external attempt with a short deadline. Workflow execution can span multiple step transactions and restarts. The handoff avoids maintaining a second calendar or extending a single send lease across an entire workflow. [Scheduler store](../../src/eshopi_agent/persistence/tasks/scheduling.py) · [Worker execution](../../src/eshopi_agent/worker/execution.py)

**Alternatives considered.** A separate polling scheduler would duplicate time-zone, missed-slot and grant behavior. Treating a workflow as an existing reminder handler would conflate enqueuing a run with external completion. Both were rejected.

## Keep registration separate from LLM tools

**Decision.** Use explicit Worker registrations keyed by (skill ID, contract version), with safe metadata projected to the existing Skills Registry where applicable. Existing Bot tool registration remains the only source of model-callable functions.

**Rationale.** The current Skills Registry is a catalog of availability and approval context. The Bot tool executor owns a separate exposure and dispatch boundary. Workflow-only entry points must preserve that distinction. [Capability catalog](../../src/eshopi_agent/bot/capabilities.py) · [Tool definitions](../../src/eshopi_agent/bot/tools.py)

**Alternatives considered.** Reusing Bot tools as workflow skills would carry transport, model schemas and confirmation assumptions into the Worker and could expose internal operations to the model.

## Parse the import once and pin the contract

**Decision.** Add a locked PyYAML dependency for the protected importer. Use an application-restricted safe loader and validate against strict versioned Pydantic models. Persist normalized JSON values and exact contract versions. Reject unsafe constructs and inputs outside the explicit size and type limits.

**Rationale.** Runtime dependencies currently have no YAML parser. PyYAML documents the safe loader boundary. A safe loader alone does not establish duplicate-key, scalar or resource policies, so the importer applies those rules explicitly. The Worker consumes the persisted representation and needs no YAML source file. [Project dependencies](../../pyproject.toml) · [PyYAML documentation](https://pyyaml.org/wiki/PyYAMLDocumentation#the-yaml-package)

**Alternatives considered.** A bespoke YAML parser adds syntax and security maintenance. Reloading source files breaks version pinning, restart recovery and protected import.

## Reuse business access and provider outcomes

**Decision.** Extract a narrow inventory projection in the existing task persistence owner and reuse its account/task state rules. Use the existing Telegram sender and retry calculation. The generic engine receives only typed values and safe outcome categories.

**Rationale.** The current account listing includes metadata and monitor views broader than the report needs. Count-only output with explicit scope filtering keeps the existing Bot listing unchanged and prevents accidental disclosure. Telegram's adapter already distinguishes acknowledged delivery, proved temporary non-delivery, permanent rejection and uncertainty. [Inventory queries](../../src/eshopi_agent/persistence/tasks/task_commands.py) · [Delivery adapter](../../src/eshopi_agent/integrations/telegram_delivery.py) · [Existing scheduled policy](../005-scheduler-background-worker/contracts/scheduled-reminders.md)

**Alternatives considered.** Using the Bot's rendered response would discard typed boundaries. Copying queries or creating a second notification provider would split business policy.

## Use existing approval and recovery boundaries

**Decision.** Reuse signed Telegram confirmation for manual start, schedule enable/rebind and pause. Authorize the pinned revision and an explicit set of scope-bound capabilities before admission. Revalidate each protected step before dispatch. Treat an unresolved effect as a review hold.

**Rationale.** Version binding and grant generations prevent new definitions or stale work from gaining authority. Durable intent and fenced outcomes distinguish reclaimable preparation from an effect that may have left the process. The Telegram notification adapter has no reliable lookup for an unacknowledged send. [Signed confirmation](../../src/eshopi_agent/bot/task_confirmation.py) · [Dispatch recovery](../../src/eshopi_agent/persistence/tasks/scheduling.py) · [Constitution](../../.specify/memory/constitution.md)

**Alternatives considered.** Authorizing whatever steps happen to be in the latest revision would expand scope silently. Restarting a whole run or resending after an unknown outcome could repeat confirmed effects.
