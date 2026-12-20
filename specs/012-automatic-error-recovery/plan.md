# Implementation Plan — Automatic Error Recovery and Retry

**Branch** `012-automatic-error-recovery` · **Date** 2026-12-19 · [Approved specification](spec.md)

## Summary

Reuse scheduled occurrences for IMAP retries, existing classification work rows for deferred items, and one PostgreSQL recovery episode per active task and operation. Deliver two kinds of safe recovery notices through the existing Bot result delivery loop. Keep the existing scheduler, Worker, Bot, account model, and provider clients.

## Technical Context

Python 3.13.18, SQLAlchemy async, Alembic and PostgreSQL. Reuse the pinned dependencies, existing PostgreSQL integration fixtures, and the locked QA harness. No new runtime roles, services, dependencies or settings. The additive revision follows `0009_conversational_replies`. Deploy the migration and grants before restarting the Worker and Bot.

## Constitution Check

| Principles | Design check |
| --- | --- |
| I–II | One small delay policy, one durable episode type, existing claim and notice mechanisms. Provider-specific classification remains in the adapters. |
| III–IV | Reviewed specification precedes implementation. Verification covers policy, restart/concurrency, scope, isolation and live smoke steps. |
| V–VI | Persist safe metadata and validate current scope before external calls and publication. Preserve manual recovery and existing role boundaries. |
| VII–VIII | Commit retry state and outcomes with their claims, preserve cursor and attempt evidence, and suppress replay after uncertain external effects. |
| IX–X | Update operator documentation, record live evidence only when observed, and leave changes for human review. |

## Phase 0 — Research

[Research decisions](research.md) document current behavior and the choices for retry ownership, classification separation and Telegram delivery.

## Phase 1 — Design

- [Data model](data-model.md) defines one new table, constraints and reuse of existing rows.
- [Recovery contract](contracts/recovery.md) defines error mapping, eligibility, progression and observable notices.
- [Quickstart](quickstart.md) defines automated checks and a minimal E2E procedure.

## Implementation Sequence

1. Add the delay policy, recovery record, additive migration and narrow grants.
2. Wire IMAP temporary failure settlement to the existing occurrence retry transition. Reuse validated snapshot persistence and the existing interval/calendar calculation on success.
3. Add classification episode gating and a bounded recovery pass to the existing Worker iteration. During an episode, release count-only delivery and process eligible deferred classification independently. After recovery, drain any remaining eligible deferred items under ordinary occurrence claims, sharing the existing preparation budget with new work.
4. Reuse result-notification claims and the Telegram poster for recovery events. Run that consumer whenever persistent task monitoring is available, even when conversational replies are disabled. Keep enrollment for existing reply sources under their existing settings.
5. Exercise the additive migration and existing regressions, run locked QA with disposable PostgreSQL, and record manual smoke evidence separately.

**Post-design review**. The design has one new persistence entity plus source kinds on the existing notice queue. An independent classification retry lease is limited to live recovery because holding the ordinary scheduled occurrence open would block later mailbox checks. Row ownership, content bounds, notification fencing and operator-controlled holds are retained.
