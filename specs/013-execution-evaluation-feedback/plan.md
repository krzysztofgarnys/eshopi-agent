# Implementation Plan: Execution Evaluation & Feedback

**Branch**: `013-execution-evaluation-feedback` (proposed) | **Date**: 2026-12-20 | **Spec**: [spec.md](spec.md)

**Status**: Implementation plan approved. The feature specification and its defaults are approved.

## Summary

Reuse the classification item and reply operation as execution evidence. Add only
nullable model and duration observations to those records. Store explicit ratings
in one small PostgreSQL table. Derive Revise, Discard, and confirmed Send
from the durable records that already prove each action. Extend the existing
Telegram draft view with two rating controls and a short negative feedback flow.

## Technical Context

| Area | Plan |
| --- | --- |
| Language and dependencies | Pinned Python 3.13.18, SQLAlchemy async, Alembic, PostgreSQL, python-telegram-bot, and the existing OpenAI adapters. |
| Runtime | Existing Bot and Worker roles and the existing Feature 011 conversational-replies setting. |
| Storage | One additive revision after `0010_email_recovery`. Two nullable observations per existing execution record and one ratings table. |
| Testing | Locked README and CI harness, PostgreSQL integration tests with restricted roles, and the isolated Telegram E2E profiles. |
| Performance and scope | No extra provider calls, mailbox reads, outgoing email, services, reporting interface, or historical backfill. Keep feedback passes bounded and use the existing task and view lifetimes. |

## Constitution Check

| Principles | Design check |
| --- | --- |
| I–II | Reuse existing records, transactions, renderers, and provider boundaries. Keep provider metadata separate from authorization and rating policy. |
| III–IV | Respect the specification and plan approval gates. Test evidence accuracy, duplicate prevention, privacy, authorization denials, and existing confirmation paths. |
| V–VI | Check the bound actor, chat, bot, current source and reply grant, open revision, and prompt expiry before accepting a rating. Keep credential access and confirmation authority in their existing roles. |
| VII–VIII | Persist a rating once by draft version. Derive action signals from committed records. Set execution metadata only under the current claim. Keep raw inputs and exception text out of evidence. |
| IX–X | Update the operator guide and record verified results. Obtain human review before implementation and merge under the existing workflow. |

Post-design review found no constitution exceptions. Tests listed in the
[quickstart](quickstart.md) must verify these design checks during implementation.

## Project Structure

### Documentation

- [Research decisions](research.md)
- [Data model](data-model.md)
- [Telegram feedback contract](contracts/telegram-feedback.md)
- [Verification quickstart](quickstart.md)

### Source code

- `alembic/versions/0011_execution_feedback.py` and `docs/credential-store-grants.sql`
- `src/eshopi_agent/shared/rows.py` and `src/eshopi_agent/shared/email_reply.py` for the
  existing execution models and a small shared rating model
- `src/eshopi_agent/worker/email_classification.py`, `email_work_repository.py`,
  `repository.py`, `email_reply_service.py`, `email_reply_repository.py`, and the two
  existing OpenAI email adapters for observation and settlement
- `src/eshopi_agent/bot/result_notifications.py`, `conversational_email_replies.py`,
  `conversation_context_repository.py`, `runtime.py`, and `email_reply_repository.py`
  for delivery, scoped prompt routing, and rating persistence
- `src/eshopi_agent/bot/outbound_email_repository.py` and existing draft payload
  lifecycle owners for comment cleanup
- Existing Worker, reply, Telegram control, and role-permission test suites

## Implementation Sequence

1. **Foundation**. Add the migration, ORM fields, rating table, constraints, and
   narrow database grants. Check upgrade of populated databases and legacy rows.
2. **Execution evidence**. Capture elapsed model-call time and validated
   provider-reported model identifiers at existing claim-fenced settlement
   paths. Verify success, known rejection, uncertainty, missing values, and
   retry/restart behavior. Covers FR-001, FR-002, and SC-001.
3. **Explicit feedback**. Keep the existing draft controls and add the two rating
   actions to authorized conversational draft results. Reuse scoped views for
   negative feedback choices and comment anchoring. Persist one rating and
   purge comment text at the draft-content boundary. Covers FR-003, FR-004,
   FR-006, FR-007, SC-002, and SC-004.
4. **Behavioral signals**. Verify the three existing action-record projections
   and their stable revision binding. Exercise replay and confirmed-send
   semantics end to end. Covers FR-005, FR-006, and SC-003.
5. **Verification and delivery**. Run the full locked harness, check role
   boundaries and regressions, and record observed smoke results. Covers FR-008.
