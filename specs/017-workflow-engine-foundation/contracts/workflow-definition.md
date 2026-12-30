# Workflow Definition YAML and Skill Contract v1

## Definition schema

Accept one UTF-8 YAML document with `format_version: 1`, a `workflow` mapping (`id`, `name`, optional `description`) and a `steps` sequence containing 1–32 entries. A step has `id`, `skill`, `contract_version` and `inputs`. Workflow and step IDs use lowercase letters, digits and hyphens, begin with a letter, and are at most 64 characters. Skill IDs use dot-separated lowercase identifier segments, at most 96 characters. The workflow name is nonempty and at most 80 characters. Description is at most 400 characters.

Each input argument has exactly one binding:

- `literal: <JSON-compatible value>` supplies data directly.
- `from: {step: <earlier-step-id>, path: [field, nested_field]}` retrieves a declared required field from a prior successful step in the same run. Follow one or more mapping keys. To pass an array, reference the whole field. Array indexing, interpolation, coercion and expression evaluation are excluded.

Cap imports at 64 KiB, mapping/sequence depth 16, and 4,096 parser nodes. Reject empty sequences and definitions with more than 32 steps. Reject multiple documents, aliases, anchors, explicit tags, merge keys, duplicate mapping keys, non-string keys, unknown fields, and non-JSON scalars. Use application-limited scalar resolution so ambiguous YAML spellings such as `on` are data strings rather than implicit booleans. Reject non-finite numeric values. No runtime source, URL, environment variable, templating, branch, loop, parallel, approval or arbitrary code directives are accepted. Values resembling commands are still literals and must pass the receiving skill's constraints. Credentials and private provider payloads are excluded from definitions. Reject known protected configuration values without echoing them in import errors.

Verify all required parameters, references to earlier unique steps and exact contract versions before persistence. For references, accept only an approved structurally compatible contract shape in v1, including scalar vs object/array and nullability. Reject missing or optional source fields and numeric or string coercion. Validate resolved inputs and outputs strictly at execution, with bounded output size of 16 KiB per step. Store normalized data only. Definition format, immutable workflow revision and the skill contract version are independent.

## Versioned skill execution contract

Register a descriptor keyed by exact `(skill_id, contract_version)` with strict input and output types, safe display metadata, an authorization action/target descriptor, effect class, and bounded retry policy. Keep descriptors available to the importer and Bot without creating Worker handlers. An executor receives resolved input plus trusted actor/chat/bot scope, run and step identity, current attempt and execution deadline. The caller supplies stable logical identity for idempotent adapters and a unique attempt token for fencing. The application resolves permitted resource references and validates the action/target before dispatch.

Use three execution classes: pure compute, scoped internal read, and external effect. V1 production effects are limited to reviewed capabilities with static authorization targets derived from the trusted run scope. The notification output from a previous step can provide message content but cannot provide a destination. Core results distinguish validated success, proved transient non-application, permanent failure, denied/approval-required and uncertainty. Providers and optional outcome verification stay behind the adapter. Verification from an explicit recovery claim is read-only and receives no dispatch permission. It returns evidence about the existing attempt only. Positive delivery evidence is never discarded or converted into a retryable failure because output validation or result persistence failed. Register compatible versions explicitly and fail closed when a pinned version is absent. Incompatible input, output or outcome semantics require a new contract version.

An adapter may report proved non-application only when its evidence rules out both an applied effect and delayed application by the original attempt. A negative lookup while submission may still complete leaves the outcome uncertain.

The Worker registry supplies execution. The Bot Skills Registry may display supported availability, scope prerequisites and associated execution versions. Workflow registration adds no entries to the Bot's separate LLM tool executor. Catalog display and gap observations grant no execution authority.

## Proposed example — Daily Email Monitoring Report

The inventory adapter reuses existing account and monitor inventory semantics under trusted scope. It produces only named count sections, such as enabled/disabled accounts and active/paused monitors attributable to that scope. Foreign-scope and unattributable monitor rows are excluded. The configured private operator's access to deployment-wide account counts uses the existing inventory policy. The generic formatter accepts a title and count sections and emits one notification of at most 4,000 UTF-16 code units. The notifier rejects invalid or protected content before intent and never splits a single step into multiple sends. The existing sender returns safe acknowledged delivery evidence.

```yaml
format_version: 1
workflow:
  id: daily-email-monitoring-report
  name: Daily Email Monitoring Report
steps:
  - id: inventory
    skill: email.monitoring_inventory
    contract_version: 1
    inputs: {}
  - id: summary
    skill: reports.format_counts
    contract_version: 1
    inputs:
      title: {literal: Daily Email Monitoring Report}
      sections: {from: {step: inventory, path: [sections]}}
  - id: notify
    skill: telegram.notify
    contract_version: 1
    inputs:
      text: {from: {step: summary, path: [text]}}
```

The operator separately binds a reviewed revision to a daily schedule and authorizes scope using the [operator contract](operator-workflows.md).

## Proposed non-email example — Stock Count Fixture

Register `fixture.stock_counts` only in the verification runtime. It accepts a typed count object and returns the same count-section shape. Compose it with the same formatter and notifier. Run with email integrations disabled and a fake or authorized disposable Telegram destination. No engine or scheduler changes are needed for this fixture.

```yaml
format_version: 1
workflow:
  id: stock-count-fixture
  name: Stock Count Fixture
steps:
  - id: counts
    skill: fixture.stock_counts
    contract_version: 1
    inputs:
      counts: {literal: {available: 4, reserved: 2}}
  - id: summary
    skill: reports.format_counts
    contract_version: 1
    inputs:
      title: {literal: Stock Count Fixture}
      sections: {from: {step: counts, path: [sections]}}
  - id: notify
    skill: telegram.notify
    contract_version: 1
    inputs:
      text: {from: {step: summary, path: [text]}}
```
