# Implementation Plan: Scheduler and Background Worker

**Feature branch**: `005-scheduler-background-worker`
**Date**: 2026-12-15 · **Spec**: [spec.md](spec.md)

## Summary

Extend Feature 004 with a separate worker process in the same modular monolith. PostgreSQL
coordinates due definitions, active grants, claims, attempts, and recovery. An application
registry dispatches reminders through a Telegram sender adapter with no model or polling
dependency. The implementation separates recovering an expired claim from deciding whether a
Telegram send can safely be retried. The resulting evidence supports the
[long-term product direction](../../docs/product-vision.md#long-term-capabilities).

## Technical Context

| Area | Decision |
| --- | --- |
| Runtime | Retain Python 3.13, uv, SQLAlchemy async, psycopg, Alembic, python-telegram-bot, and tzdata. Add no dependency or service beyond the worker process. |
| Storage | Add a next due cursor to existing tasks and add delivery grants, occurrences, attempt history, and compact missed-slot summaries to PostgreSQL 18. Existing enabled tasks migrate with no grant or runnable time. |
| Scheduling | Use UTC elapsed arithmetic for intervals and local-date arithmetic for calendar schedules. Apply the approved DST, late-window, and retry rules. |
| Coordination | PostgreSQL READ COMMITTED, short row locks, `SKIP LOCKED`, unique occurrence and open-task constraints, and fencing for state transitions. |
| Runtime limits | Start with one in-flight send per worker, one open occurrence per task, pages of at most 16 rows per pass, and a two-second idle poll. Use existing finite database timeouts, separate 30-second pre-dispatch and dispatch lifetimes, and a maximum 10-second Telegram call within the remaining budgets. |
| Testing | Use the existing locked QA harness and PostgreSQL-marked suite. Inject a clock and sender outcomes in unit tests. Use independent PostgreSQL connections and deterministic barriers for race and restart tests. |
| Deployment | One authorized user and one protected deployment identity shared by polling and all workers. The worker starts independently and performs no Telegram polling or LLM generation. |

## Constitution Check

| Principles | Before research | After design |
| --- | --- | --- |
| I–II | Pass | Keep the worker in the monolith, reuse persistence and Telegram infrastructure, and isolate the reminder handler from provider types. |
| III–IV | Pass | The specification and plan were approved before implementation. Automated checks cover time rules, concurrency, failures, recovery, and denials. |
| V–VI | Pass | Grant recurring delivery only through a signed, explicit user confirmation. Check owner, bot, private chat, grant and task state before every attempt. Keep secrets out of history and logs. |
| VII–VIII | Pass | Persist occurrence, ownership, intent and outcomes. Recover only safe work. Hold uncertain deliveries for review and correlate events to the occurrence. |
| IX–X | Pass | Update architecture and operator docs, link acceptance evidence, and retain human review before merge. |

## Project Structure

### Documentation (this feature)

[Research](research.md), [data model](data-model.md), [worker and Telegram contract](contracts/scheduled-reminders.md),
and [quickstart](quickstart.md) accompany this plan.

### Source Code (repository root)

| Path | Responsibility |
| --- | --- |
| `src/eshopi_agent/shared/tasks.py`, `src/eshopi_agent/bot/task_tools.py`, `src/eshopi_agent/bot/task_management.py`, `src/eshopi_agent/bot/task_confirmation.py` | Preserve task lifecycle and signed confirmations. Add explicit recurring grant scope to create and resume previews, including explicit resume of enabled legacy or held definitions. Store the grant and cursor with the existing mutation receipt. |
| `src/eshopi_agent/bot/task_repository.py`, `src/eshopi_agent/worker/repository.py`, `src/eshopi_agent/shared/database.py`, `src/eshopi_agent/shared/rows.py`, `alembic/versions/0002_scheduled_reminders.py` | Share PostgreSQL sessions and schema mappings. Apply task and grant changes together, coordinate claims and dispatch, and persist history. |
| `src/eshopi_agent/shared/scheduling.py`, `src/eshopi_agent/worker/execution.py` | Separate schedule and cursor calculations from execution. The execution module owns typed routing and the in-process registry, with reminder business logic behind the registered handler. |
| `src/eshopi_agent/worker/__main__.py`, `src/eshopi_agent/worker/runtime.py`, `src/eshopi_agent/worker/telegram_delivery.py` | Independent worker entry point, cooperative shutdown, protected config, and bounded send-only Telegram adapter. |
| `tests/test_scheduling.py`, `tests/test_scheduled_execution.py`, `tests/test_scheduled_worker.py`, `tests/test_scheduled_repository.py` | Clock and DST cases, authorization and delivery classification, shutdown, real PostgreSQL locking, persistence and recovery. Extend existing task and Telegram adapter tests as needed. |
| `README.md`, `docs/architecture.md`, `specs/005-scheduler-background-worker/quickstart.md` | Deployment, operational limits, and acceptance evidence. |

### Execution flow

1. **Authorize.** App-authored create and resume previews explicitly describe recurring
   delivery and bind the actual bot and private chat from trusted transport metadata. Freeze
   complete reminder fields or the existing immutable task definition in the preview. Commit
   grant, UTC next due time and mutation receipt together. A pause or delete revokes the grant
   and clears the cursor in its lifecycle transaction. Cancel the task's one open occurrence
   in that transaction if it has no in-flight dispatch intent. An already authorized, unheld
   resume for the identical scope is a no-op that preserves cadence.
2. **Materialize.** In a short transaction select up to 16 indexed eligible due task rows,
   ordered by due time and ID and locked with `FOR UPDATE SKIP LOCKED`. Use a database clock
   sample after locks. Skip tasks with an open occurrence. Calculate the most recent eligible
   due slot and first strictly future slot arithmetically. Record at most one downtime range
   and one coalesced DST summary per task cycle, insert at most one occurrence, and advance
   the cursor atomically. A skipped-only cycle advances the cursor without a queue entry.
   Keep the unique occurrence key and database partial uniqueness for open occurrences.
   For calendar work, jump directly to the daily or weekly slot nearest the clock sample
   and inspect up to eight neighboring nominal candidates in each direction. If there is no
   valid future slot in that fixed search, record a calculation failure and hold the task
   for operator review. Long overdue ranges use summary bounds without walking past days.
3. **Claim.** With available send capacity, lock one ready, due retry, or expired pre-dispatch
   claim using indexed predicates and `SKIP LOCKED`. Assign a fresh UUID claim token and
   database expiry in the same transaction. Lease recovery before dispatch leaves attempt
   counts unchanged. Index expired dispatch intents separately and recover them into review.
   A retry that has exceeded its deadline becomes terminal without a provider call.
4. **Authorize dispatch and write intent.** Lock task, then grant, then occurrence and attempt
   where relevant. Recheck owner, active scope, state, task type, current claim token and expiry,
   and timing policy. Skip an unstarted occurrence that has become too old or is superseded by
   a newer due slot. Cancel stale grant work. Resolve the handler in the execution layer.
   If eligible, commit the unique attempt and transition to dispatching with its deadline.
   This commit is the dispatch authorization
   boundary. Use a fresh read of exact marker and token to resolve an ambiguous commit. Send
   only if still verified and within the permit deadline. Keep transactions out of the network
   call. The original process may dispatch the attempt at most once.
5. **Record result.** Accept outcomes only for the matching dispatch token, state and unexpired
   permit. On acknowledged delivery, store the validated provider reference with the terminal
   occurrence update. On proved temporary non-delivery, compute the next bounded retry time
   from the retry policy and provider delay. Permanent or exhausted failures are terminal. An ambiguous
   response, expired dispatched intent, or interrupted completion without durable proof goes
   to review and holds the task. Old finalizers cannot overwrite any terminal outcome.
6. **Recover and shut down.** Interleave bounded recovery, materialization, and dispatch passes.
   On shutdown, stop acquiring work and settle the current send within its deadline when
   possible. Reclaim work only when there was no committed dispatch intent. A hold clears
   the runnable cursor and blocks new sends, including after a prior resume that preceded the
   uncertain result. Pause/delete/hold and stale-grant cancellations preserve previously
   recorded history; other workers discard invalid queued work in bounded passes.

### Decision boundaries and trade-offs

- A worker never transfers an existing dispatch permit to a different process. If its local
  permit expires before HTTP handoff it must give up, and if an attempt may have left the
  process only evidence of its result can justify retry. A pause after committed dispatch
  authorization cannot guarantee recall across the local-to-Telegram boundary.
- A retry holds that task's one open occurrence, so later slots can be skipped under the
  missed policy. Other tasks can keep running. Expired claims, skipped history writes and
  backlog draining have bounded per-pass cost, independent of outage length. The 16-row cap
  bounds writes and objects loaded in a pass; query deadlines guard the indexed scans.
- Histories grow with actual attempts and compact missed summaries. Persist the registered type
  with copied task and occurrence identifiers so later reviewers can group outcomes even after
  deletion. Retain safe categorical reasons and the existing authorization references. This
  leaves evaluation and reflection to later readers of the evidence. Automatic retention,
  a history UI, feedback and behavior-version storage, and learning runtimes are outside scope.
- The worker registry receives application-owned inputs, including the verified grant and
  occurrence. Handlers return a typed outcome and cannot change the scheduler's state or retry
  policy. Add future handlers by registering them with their own domain input and authorized
  scope. Verify this boundary with a test-only handler. Feature 005 keeps the existing reminder
  definition and grant shape. Later capabilities can add their own validation and storage
  without adding business rules to the scheduler.

## Complexity Tracking

No constitution exceptions. The database lease covers pre-dispatch recovery. The separate
attempt record is needed because an external send cannot be committed together with a
PostgreSQL transaction.
