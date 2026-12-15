# Implementation Plan: Tool Calling and Task Management

**Branch**: `004-tool-calling-task-management` | **Date**: 2026-12-14 | **Spec**: [spec.md](spec.md)

## Summary

Extend async polling with opt-in task management. The OpenAI adapter proposes one action. A
provider-neutral registry validates the proposal and distinguishes reads from mutations. List
requests run immediately after authorization. The bot previews every mutation and requires an
exact, expiring confirmation checked by application code before a PostgreSQL write. Task
replies come from verified application outcomes. Preserve conversation mode when task mode is off.

## Technical Context

| Area | Proposed design |
| --- | --- |
| Runtime | Retain Python 3.13, uv, the installed package, existing async Telegram polling and OpenAI SDK. |
| Dependencies | Lock direct Pydantic v2, SQLAlchemy 2, Alembic, psycopg 3 with portable binary installation, and tzdata. Pin compatible releases when implementing and verify locked installation on Windows and Linux CI. |
| Storage | PostgreSQL 18, one named local Compose volume, async SQLAlchemy with psycopg at runtime, sync SQLAlchemy URL for Alembic. |
| Configuration | `ESHOPI_TASKS_ENABLED=true` requires existing LLM opt-in, a model with Responses function calling, and a protected database URL. Default off. Keep schema migration explicit. In task mode, missing dependencies produce a safe task-unavailable reply and leave `/start` usable. |
| Runtime limits | One Responses request and at most one dispatch per eligible update. Retain the 10-second model deadline, 512 output tokens, no SDK retries, and 2,000-character input and reply limits. Bound database connect, lock and statement waits. |
| Testing | Existing uv/Ruff/Mypy/Pytest commands; mock Telegram and OpenAI. Add a PostgreSQL pytest marker and required CI service-backed invocation in the existing quality job. The default local suite needs no running services. |
| Scope | One configured user and one bot process. Durable reminder definitions and mutation receipts; process-local confirmation handling. No scheduler, worker, persistent conversation, credentials in prompts, or external business integration. |

See [research](research.md) for supporting choices. The [data model](data-model.md),
[Telegram and tool contract](contracts/task-management.md), and [quickstart](quickstart.md)
define the design and planned validation.

## Constitution Check

| Principles | Before research | After design |
| --- | --- | --- |
| I–II | Pass | One registry with registered schemas, effect metadata and handlers, one provider request, and one repository. Domain rules take plain application types. |
| III–IV | Pass | Spec and plan are approved. Tasks require success, denials, failure recovery, replay, and real PostgreSQL checks. |
| V–VI | Pass | Existing operator opt-in and private identity gate provider calls. The executor checks actor, action, scope and target before access. Mutations need a valid app-issued proof of explicit confirmation. |
| VII–VIII | Pass | Authenticate expiring previews, consume approvals once, and persist definitions and write receipts atomically. On uncertain commit verify through a fresh connection, report uncertainty if unresolved, and avoid automatic retries or resends. Record timestamped request, actor, action and outcome without content or secrets. |
| IX–X | Pass | Implementation updates usage and architecture guidance, records acceptance evidence, and requires human review before merge. |

## Project Structure

### Documentation (this feature)

Specification and checklist, implementation plan, research, data model, task-management contract,
quickstart, and implementation tasks live in this feature directory.

### Source Code (repository root)

| Path | Responsibility |
| --- | --- |
| `src/eshopi_agent/bot/llm.py`, `src/eshopi_agent/bot/openai_llm.py` | Add provider-neutral proposal types and map Responses function calls into them. Preserve ordinary text generation. |
| `src/eshopi_agent/shared/tasks.py` | Define task value objects, lifecycle rules and a narrow repository interface with no SDK or ORM types. |
| `src/eshopi_agent/bot/tools.py` | Small provider- and transport-neutral registry and executor. An entry defines name, Pydantic arguments, read or write effect, and a typed handler. Reject unknown names, validate locally, recheck authorization, and require app-verified proof for writes. |
| `src/eshopi_agent/bot/task_tools.py` | Register five task operations with their schemas, scope rules and typed handlers. Normalize intervals and resolve mutation previews to exact targets. |
| `src/eshopi_agent/bot/task_confirmation.py` | Authenticate app-authored previews, verify expiry and exact actor/chat/bot/operation scope, and consume a proposal once in process. |
| `src/eshopi_agent/bot/task_management.py` | Coordinate proposal and confirmation paths, input protection, one provider request for an ordinary turn, safe replies and audit. |
| `src/eshopi_agent/bot/task_repository.py` | Map task records and receipts, resolve scoped targets, run transactions, and translate database outcomes. |
| `src/eshopi_agent/bot/runtime.py` | Add trusted delivery context, mode wiring, startup/shutdown, private gating and same-chat replies. |
| `compose.yml`, `alembic.ini`, `alembic/env.py`, `alembic/versions/0001_task_management.py` | Local database, protected migration configuration and initial schema. |
| `tests/test_task_tools.py`, `tests/test_task_confirmation.py`, `tests/test_task_management.py`, `tests/test_task_repository.py` | Application rules, mocked workflows and real PostgreSQL cases. Extend existing OpenAI and Telegram tests. |
| `pyproject.toml`, `uv.lock`, `.github/workflows/quality.yml`, `.env.example`, `README.md`, `docs/architecture.md` | Dependencies, QA service, safe setup and project guidance aligned with the feature. |

### Execution flow

1. Preserve existing message, opt-in and private identity checks. Telegram supplies trusted
   actor, chat, bot, original message identity and time, and correlation ID. Dispatch an exact
   `/confirm` reply through the application confirmation path before any provider inference.
2. Reject invalid or credential-bearing text and input containing the reserved preview marker.
   For an eligible ordinary message, call OpenAI
   once with current text, fixed instructions and the five registry schemas. Keep
   `store=false`, `tool_choice=auto`, `parallel_tool_calls=false`, finite limits and no
   provider follow-up. Ignore free-form output. Zero calls produce fixed guidance; malformed,
   unknown or multiple calls fail closed.
3. Validate the proposal with Pydantic and recheck the actor and action. Dispatch an eligible
   read immediately. For a mutation, run read-only preparation to normalize arguments,
   resolve any selector under owner scope, and check a receipt for that original delivery.
   Construct the exact preview. This path cannot write tasks, consume confirmations, or
   insert receipts, even if the model misclassifies a question or negation.
4. Sign the complete app-authored preview with HMAC-SHA-256 using a random process key.
   Bind the operation, concrete target or normalized create arguments, actor, chat, bot,
   original proposal key, and expiry derived from the Telegram message timestamp. Do not
   truncate the preview. Require a direct reply with exactly `/confirm` from the same
   authorized actor and private chat. Verify the original bot author, exact signed body,
   expiry, scope and current authorization before accepting. A missing original message
   asks for a fresh proposal. A restart rotates the key.
5. Check and mark the proposal identity consumed synchronously before awaiting execution.
   Keep the in-memory set only until expiry and prune expired entries on accepted confirmations.
   For an authorized
   write, the executor verifies the proof matches the exact registered operation and arguments,
   then invokes the handler. In a short transaction, claim the receipt using the original
   proposal key, resolve the signed UUID under owner scope and lock it when applicable, and
   commit the receipt with the write or confirmed already-satisfied state. There is no model
   access and no selector substitution. Roll back on failure. An accepted preview stays
   consumed in that process even if the transaction fails.
6. Render a fixed application reply. On uncertain commit, verify by receipt in a fresh
   connection. If unresolved, report uncertainty and suggest a fresh list before requesting
   another change. Telegram rechecks the private destination and sends once. Keep diagnostic
   fields content-free and link the confirmation to the proposal.

### Structure decision

Use the existing modular monolith and a fixed registry. Separate proposal validation and
read-only preparation from execution. The generic executor uses application-supplied actor,
policy and a verified confirmation for write entries, with no Telegram, OpenAI or task imports.
Task-specific schemas, storage and target rules reside in task modules. Future email and Allegro
tools can register their own schema, effect, authorization and handler without changing dispatch.
Feature 004 adds no email or Allegro adapters, plugin loader, or grant framework.

The confirmation contract uses the original Telegram reply body and a short-lived process key.
It needs no pending-proposal store, queue, extra service, or new secret configuration. Telegram
metadata establishes the reply relationship. The signature authenticates the exact preview and
prevents an older conversational reply or copied text from becoming an approval.

### Review decisions

Feature 004 uses a five-minute explicit reply window, process-local preview validity, and
one confirmation per mutation. Scope distinguishes interval duration from calendar-local daily
and weekly schedules. The configuration stays opt-in.

## Complexity Tracking

No constitution exceptions. The expiry-pruned in-memory consumption record enforces single-use
approval within the short window; the durable receipt remains the authority for committed writes.
