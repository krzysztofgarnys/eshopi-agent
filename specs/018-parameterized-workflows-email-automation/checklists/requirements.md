# Specification quality checklist

**Feature** [018 specification](../spec.md) · **Reviewed** 2026-12-31 · **Analysis corrections** 2027-01-01

## Content quality

- [x] Business objective, eight prioritized independent user scenarios, requirements, entities, outcomes and assumptions are present.
- [x] Stories describe the operator's observable outcome. External contracts, current implementation evidence and possible design changes are identified separately.
- [x] The four YAML proposals are separate files. The engine is independent of their identities and step order.

## Requirement completeness

- [x] Typed parameters, omission, validation phases, effective scope, stable schedule identity and existing v1 interpretation are specified.
- [x] Each proposed skill declares inputs, outputs, authority, side effects, empty behavior and recovery under the common rules.
- [x] Recovery covers partial batches, source lifetime, uncertain calls, concurrent claims, grants, handoff and rollback.
- [x] Prioritized scenarios, quantitative outcomes and V1–V19 cover positive, negative, migration and architectural acceptance cases.
- [x] Scope exclusions, dependencies, limits of existing evidence and risks are explicit.
- [x] Human review decisions are incorporated, including scoped recurring draft consent, resolve/reopen behavior, prospective reception coverage, default limit 50, reporting zones, stable schedule UUIDs, synchronization continuity and all four YAML workflows.
- [x] The daily summary example binds its reporting timezone parameter. Verification covers both manual and interval defaults and overrides, as well as calendar schedule precedence.
- [x] Resolution, reopening, revocation and mailbox continuity are reflected across the contract, acceptance scenarios and verification criteria.
- [x] Per-run defaults, bounds, deterministic tie-breaking, backlog progress and failure isolation have measurable acceptance cases.
- [x] Daily operator controls distinguish protected provider dispatch from message selection, including races, uncertain usage, exhaustion notices, reset and recovery.
- [x] The five registered batch kinds have positive and negative import cases independent of runtime scope checks.
- [x] Timing, invocation and optional token metrics have controlled examples covering unknown values and safe visibility.
- [x] Existing resource controls, incremental complexity and the approved scope are recorded.

## Feature readiness

- [x] Actual-file checks, fifth composition, PostgreSQL/role tests and manual Telegram evidence requirements are specified.
- [x] Plan refinements specify original-generation notification recovery, preview identity, attempt accounting and writer-safe validation.
- [x] Refined design approved for task generation. The 78 tasks are defined and unchecked.
- [x] Historical 017 verification retains its recorded status. 018 execution tests are prospective.
- [x] Final human specification approval granted, including the operator AI resource policy.

- [x] [Persistence](../data-model.md) specifies canonical identity, safe legacy migration, lock order, cross-writer settlement and [PostgreSQL isolation](../quickstart.md#postgresql-isolation).
- [x] [Authorization](../contracts/email-operations.md) covers independent permissions, signed reset, atomic publication and prompt evidence. [Runtime](../contracts/workflow-runtime.md) covers retirement, inherited permissions and bounded turns.
- [x] Submission evidence, triggering charge and exhaustion commit, performance gate, repeated-selector verification and separate fixture/production checkpoints are specified.
- [x] [Traceability](../tasks.md#requirements-and-verification-traceability) includes FR-01–FR-19, V1–V19, all 12 success criteria and delivery evidence.
- [x] Human approval of [M5](../plan.md#analysis-remediation) is reflected in the shared selection rule, conflict checks, recovery and independent daily allowances.
- [ ] Final human review of the revised documentation and consistency assessment.

Runtime, PostgreSQL, performance and manual Telegram verification are **NOT RUN**. Feature 017 deferred results remain unchanged.
