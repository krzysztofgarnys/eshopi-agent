# Implementation Plan: Prompt Improvement Agent

**Branch**: `015-prompt-improvement-agent` | **Date**: 2026-12-25 | **Specification**: [spec.md](spec.md)

**Review status**: The requester approved the specification, plan, feedback coverage clarification, and task list for implementation.

## Summary

Add one on-demand `improve` subcommand to Feature 014's protected operator CLI. Capture the active prompt and activation, reduce eligible Feature 013 ratings and Feature 014 failures to safe signals, and request at most one candidate. Evaluate the captured baseline and inactive candidate using Feature 014 on one reviewed synthetic revision. Return a recommendation with case-level evidence. Explicit activation remains a separate Feature 014 operation.

## Technical Context

| Area | Design |
| --- | --- |
| Language and dependencies | Python 3.13, locked uv environment, SQLAlchemy async, Alembic, PostgreSQL, Pydantic, and the existing OpenAI Responses client. |
| Runtime | One local operator invocation in the existing deployment and provider-only setup. |
| Storage | Reuse existing prompt, evaluation, and feedback records. Add one owner-only improvement audit table to bind the request, captured activation, candidate, and evaluation pair. |
| Bounds | Read up to 100 recent matching rating keys and 10 matching reports per request. Use one proposal call capped at 10 seconds and 512 output tokens. Reuse 24 cases, 48 provider calls, and 300 seconds per evaluation, with the existing per-call limits. The maximum is 97 provider calls and 610 seconds in provider stages. Cap the whole invocation's work at 660 seconds, including database work, and bound best-effort interruption cleanup separately. |
| Test environment | Existing pytest, lint, formatting, and type checks. Use provider doubles and disposable PostgreSQL for joins, role checks, audit consistency, and activation races. |
| Scope | One of classification or reply, including AI revision. Dataset extensions are authored and reviewed through Feature 014's packaged dataset process. |

## Constitution Check

| Principles | Design check |
| --- | --- |
| I–II | One command, one audit record per authorized request, existing persistence and provider adapters, and a recommendation rule independent of provider calls. |
| III–IV | Specification approval is recorded. Human plan approval precedes task generation and implementation. Acceptance coverage includes the passing baseline, extended-suite fix, permission denials, and stale evidence. |
| V–VI | Check the deployment database owner, an explicit provider opt-in, protected provider settings, and the source grants. Project safe fields only. Generation gets no tools. Only the existing explicit activation transaction can select a prompt. |
| VII–VIII | Commit candidate and provenance together, persist safe stage outcomes, and treat unfinished work as ineligible. Production claims, recovery, and delivery stay on their existing paths. |
| IX–X | Document usage and map checks to acceptance criteria. A human reviews the plan and must review any eventual merge. |

Post-design review found no constitution exceptions. The new durable association is needed to audit early exits and reject old evidence after a restore to the same version.

## Project Structure

| Location | Planned change |
| --- | --- |
| `src/eshopi_agent/prompt_ops.py` | Add the owner command and share provider setup, prompt text validation, and the evaluation entry point with existing commands. |
| `src/eshopi_agent/prompt_improvement.py` | Orchestrate bounded evidence selection, proposal, paired evaluation, and recommendation. |
| `src/eshopi_agent/shared/prompt_versions.py`, `alembic/versions/` | Store the request and its associations. Reuse owner transactions and add a provenance check for improvement candidates inside activation. |
| `src/eshopi_agent/bot/openai_llm.py`, `src/eshopi_agent/prompt_eval.py` | Reuse the tool-free provider client with strict proposal validation and a per-call authorization check for improvement evaluation. |
| `src/eshopi_agent/prompt_eval_cases.py` | Publish reviewed additive synthetic revisions alongside their parents. Keep a small, optional list of reviewed feedback reason code and synthetic case ID pairs in each applicable revision. |
| `tests/`, `README.md`, `docs/current-functionality.md` | Verify operator and application behavior and document the new workflow. |

## Design and Review

1. **Authorize and gather evidence.** Reuse the database-owner check. Capture the baseline version and activation together. Select bounded, scored synthetic failures on compatible definitions and retained Feature 013 negative ratings attributable to the exact rated revision and baseline prompt. Retained structured feedback can qualify after supersession, discard, outbound handoff, or draft-content expiry. Revalidate the original reply and monitor grants under the selected current scope. Reuse Feature 013's audit retention boundary and project only structured fields. A scope grant and provider opt-in are independent checks. Return insufficient evidence before calling the model. Covers FR-001–FR-003 and SC-001 and SC-004.
2. **Generate and register.** Request one short capability-specific instruction addendum. Preserve the baseline text and existing application protections. Reject a refusal, invalid, unsafe, empty, or unchanged proposal. Register the combined instructions as an inactive immutable version and bind it to the request in the same transaction. Covers FR-004 and SC-001.
3. **Evaluate and recommend.** Reuse Feature 014's stored evaluations and comparison against one verified packaged revision and one effective configuration. Check freshness by activation ID. Report comparable gains, ties, losses, and candidate safety failures. Determine uncovered themes by checking observed authorized reason codes against the revision's reviewed associations. Include populated associations in the revision identity and preserve existing identities for definitions without associations. Treat missing, incompatible, or stale evidence as inconclusive. Use a reviewed additive revision to demonstrate the feedback-derived correction. Covers FR-005–FR-006 and SC-002 and SC-005.
4. **Preserve approval and audit.** Finalize the safe outcome under the request ID. Keep the existing explicit activation command and checks. For an improvement candidate, verify its completed pair and original activation inside the existing lock before applying those checks. Existing manually registered versions follow the existing Feature 014 path. Verify denied attempts, restoration to the same version, and failure or interruption at each durable boundary. Covers FR-007–FR-008 and SC-003–SC-005.

## Design Artifacts

- [Research and decisions](research.md)
- [Data model](data-model.md)
- [Operator contract](contracts/prompt-improvement.md)
- [Verification quickstart](quickstart.md)

The approved design includes the command options, numeric bounds, additive instruction format, owner-only audit association, [historical feedback eligibility rules](data-model.md#evidence-projection), and [reviewed theme associations](data-model.md#reviewed-feedback-theme-associations).
