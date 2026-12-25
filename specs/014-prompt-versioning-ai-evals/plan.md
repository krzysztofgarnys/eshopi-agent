# Implementation Plan: Prompt Versioning & AI Evals

**Branch**: `014-prompt-versioning-ai-evals` | **Date**: 2026-12-22 | **Spec**: [spec.md](spec.md)

**Status**: Plan approved, including the integrity and audit revisions.

## Summary

Seed the current email instructions as immutable baseline versions. Pin the version
in the existing classification submit and reply dispatch transactions so Feature 013
records identify the selected prompt without changing recovery or delivery. Add an
operator-run command for registering prompts, evaluating reviewed synthetic datasets,
comparing reports, and explicitly activating or restoring a version.

The reply judge uses the existing reply adapter's OpenAI client and protected API key.
It takes an independently selected model and a separate, versioned evaluation prompt.
It runs once per eligible rendered synthetic reply and returns three validated verdicts.
Classification and safety stay deterministic.

## Technical Context

| Area | Plan |
| --- | --- |
| Language and dependencies | Python 3.13.18, uv, SQLAlchemy async, Alembic, PostgreSQL, Pydantic, and the existing OpenAI Responses adapters. |
| Runtime | Existing Bot and Worker roles. One synchronous operator command lifecycle per invocation, using async I/O internally. |
| Storage | Additive migration after `0011_execution_feedback`, nullable references on the two existing execution records, and three small tables for prompt versions, activation history, and evaluation runs. Package datasets and judge prompts in source, and use Python's standard-library SHA-256 for their content identities. |
| Evaluation limits | Evaluate at most 24 cases, 48 provider calls, and 300 seconds per run. Use the existing 8-second classification and 20-second reply limits and a 20-second judge limit, each capped by remaining run time. Cap judge output at 256 tokens. |
| Testing | Locked pytest and static checks, mocked provider calls, disposable PostgreSQL role and concurrency checks, and an explicitly authorized synthetic live smoke. |
| Scope | Two production prompt families and one reply judge. Existing grants, production models, request and output boundaries, and delivery flows keep their current behavior. |

## Constitution Check

| Principles | Design check |
| --- | --- |
| I–II | Reuse the two email adapters, existing rendering and validation, transaction fences, and database administrator workflow. Use reviewed fixtures and one judge rubric. |
| III–IV | Respect both human gates. Verify baseline equivalence, attribution, recovery, evaluation isolation, score handling, concurrency, and denied operations. |
| V–VI | Reuse the protected Worker provider key in the operator command without loading mailbox keys or Telegram credentials. Restrict command execution to the existing protected database owner. The judge receives synthetic data, has no tools, and cannot authorize actions. |
| VII–VIII | Pin selection before submission, preserve all existing recovery rules, and serialize activation and rollback. Persist safe run and activation evidence. Interrupted evaluations are ineligible and do not resume automatically. |
| IX–X | Document role grants, migration order, and operator commands. Link acceptance evidence at implementation and obtain human approval before implementation and merge. |

The post-design review found no constitution exceptions. The
[quickstart](quickstart.md) records local verification and the live smoke procedure.

## Project Structure

### Documentation

- [Research decisions](research.md)
- [Data model](data-model.md)
- [Operator command and judge contract](contracts/prompt-ops.md)
- [Verification quickstart](quickstart.md)

### Source Code

- `alembic/versions/` for the additive migration and `docs/credential-store-grants.sql`
  for Worker access. Use `shared/rows.py` and `shared/email_reply.py` for the existing
  execution rows and a focused shared prompt persistence module for the new records.
- `src/eshopi_agent/worker/repository.py`, `email_work_repository.py`,
  `email_classification.py`, `email_reply_repository.py`, and `email_reply_service.py`
  for the two existing claim-fenced paths. Use `openai_email_classification.py`
  and `openai_email_reply.py` for versioned instructions and provider calls.
- `src/eshopi_agent/prompt_ops.py` and a focused evaluation module for the operator
  command, reports, and checks. Package reviewed dataset revisions and the judge prompt
  under the existing Python package so installed commands use the same material.
- `scripts/setup-env.ps1` for provider-only loading from the existing protected
  Worker profile. Keep the existing startup parameter sets and preflight unchanged.
- `tests/` for prompt, evaluation, migration, access, and recovery verification.
  Update the operator usage and deployment notes in `README.md`.

## Implementation Sequence

1. **Persistence and baseline parity**. Seed exact current instructions, install narrow
   grants, and pin the selected version alongside existing submit/dispatch intent.
   Verify legacy nulls, in-flight work, and recovery. Covers FR-001, FR-002, FR-009,
   and SC-001.
2. **Synthetic evaluation**. Reuse classification fixtures and reply regression
   cases, candidate request construction, output filtering, and reply rendering.
   Add strict judge verdicts using the same client, credentials, and transport
   protections. Verify packaged dataset and applicable judge prompt identities
   before provider calls and persist them with safe run results under fixed
   budgets. Covers FR-003 through
   FR-006 and SC-002 and SC-005.
3. **Comparison and operator control**. Match dataset and applicable judge prompt
   SHA-256 identities, check revisions, and model settings. Reverify referenced
   definitions before activation. Serialize explicit activation and restoration
   and record transition time in the database on insertion within the same
   successful transaction. Covers FR-007, FR-008,
   SC-003, and SC-004.
4. **Regression and rollout**. Verify role grants, update usage and migration
   guidance, and record observed results against all five success criteria.
