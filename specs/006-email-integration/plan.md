# Implementation Plan: Email Integration

**Feature**: 006 | **Date**: 2026-12-15 | **Spec**: [spec.md](spec.md)
**Status**: Approved, including the account provisioning and smoke-test remedies.
Implementation authorized and locally verified.
**Workspace**: `006-email-integration` branch.

## Summary

Register an email-monitor task in the existing worker. A worker establishes or
advances a read-only IMAP UID cursor and commits any discovered notification batch
with the cursor. A separate, freshly authorized Telegram dispatch uses the existing
durable intent, retry, and uncertainty policy. The bot manages task definitions and
confirmation using provisioned aliases. It has no mailbox credentials or IMAP client.

## Technical Context

| Area | Proposed design |
| --- | --- |
| Runtime | Python 3.13, standard-library IMAP and TLS, existing Telegram adapter, SQLAlchemy, psycopg, Alembic and PostgreSQL. |
| Deployment | Keep the current bot and worker commands and deployment. Use a protected operator command for account metadata and worker-only secret injection. |
| Scheduling | Preserve existing interval, daily, weekly, DST and missed-slot policy. Each scheduled run processes at most one bounded UID window or one pending batch. Missed scheduler slots do not erase mailbox progress. |
| Limits | Begin with one UID window of at most 256 numeric UIDs and one notification batch per occurrence. Use one bounded IMAP operation per active worker with a proposed 15-second deadline within the current 30-second claim, and the existing Telegram send budget and retry limits. |
| Protocol | Implicit TLS with certificate and hostname validation, verified read-only INBOX selection and UID-only enumeration. |
| Verification | Existing QA and PostgreSQL harness, deterministic protocol fixtures and race tests, plus a two-account live smoke test using disposable mailboxes. |

## Constitution Check

| Principles | Before research | After design |
| --- | --- | --- |
| I through II | Pass | Reuse the scheduler and PostgreSQL coordination. Only the email handler and adapter understand IMAP. Keep the bot and worker independently importable. |
| III through IV | Pass | Approved specification governs scope. The validation matrix covers mailbox, authorization, delivery, restart and migration cases. |
| V through VI | Pass | Worker-only secrets and verified read-only TLS. The application rechecks the exact recurring grant before either external operation. |
| VII through VIII | Pass | Atomic cursor and batch commits, fenced claims, bounded retries, and categorical correlated history preserve evidence without storing mail content. |
| IX through X | Pass | Update operator documentation with the shipped behavior during implementation. Plan approval gates task generation. Implementation and merge require separate human authorization. |

## Project Structure

| Package or artifact | Responsibility |
| --- | --- |
| `src/eshopi_agent/bot/` | Alias selection, typed tool arguments and exact confirmation previews. Reuse lifecycle tools, authorization and receipts for both task types. |
| `src/eshopi_agent/worker/` | Register the email handler. Keep provider adapter, account provisioning entry point, email read preparation, and durable batch handling here. Reuse shared scheduler claiming and the Telegram sender. |
| `src/eshopi_agent/shared/` | Extend common task and scope types and database mappings. Keep SQL schema visible to Alembic. |
| `alembic/versions/` | One new migration after 0002. Preserve reminder definitions, grants, cursors, receipts, and history. |
| `tests/` | Protocol contract tests, bot and worker unit cases, migration and PostgreSQL concurrency tests. |
| `README.md`, `docs/architecture.md`, `docs/product-vision.md` | During implementation align runbook and product guidance with multiple accounts for one user. Keep future AI separately scoped. |

## Execution Flow

1. **Provision and confirm.** The operator provisions an account identity, alias and
   credential reference outside chat. PostgreSQL enforces separate uniqueness
   constraints on the normalized host, effective port and exact login tuple and on the
   canonical credential reference. Both include disabled accounts. The provisioning
   command keeps these fields immutable and rejects collisions without contacting IMAP.
   The worker resolves only the reference bound to the authorized account. Telegram
   previews bind the stable account ID,
   account authorization generation, schedule, read action and count-only destination.
   Creation or resume commits a matching grant, task state and mutation receipt.
2. **Claim and authorize read.** Reuse the occurrence claim and lease. Before connecting,
   check the current task, grant, account generation, configured worker identity and
   claim. Use read-only IMAP outside the database transaction.
3. **Prepare the result.** Establish the first baseline, or inspect one finite UID
   range. A fenced transaction checks the cursor revision and commits advance plus the
   pending batch together. An empty or baseline result completes without a Telegram
   attempt. A temporary IMAP failure leaves the cursor unchanged and waits for the
   next normal occurrence. An incompatible namespace or security failure holds the monitor.
4. **Send and settle.** A pending batch takes priority over scanning. Recheck the grant,
   batch, and claim before committing a Telegram intent. Retries reuse the exact batch
   and never reread mail. Write batch, attempt and occurrence outcomes atomically.
   An unresolved dispatch is terminal for that batch. The operator reviews it and
   confirms resume for future mail, with no replay.
5. **Recover and isolate.** An expired read claim can be reclaimed because the read
   changes no mailbox state. An expired Telegram intent follows the existing review
   rules. Lock only short transactions, use a fixed lock order, and fence result
   writes with original scope and tokens. Preserve progress on pause and use a new
   baseline after deletion and recreation.

## Verification

| Acceptance | Planned evidence |
| --- | --- |
| SC-001 | Confirm two account-scoped monitors. Verify lifecycle isolation, stale or replayed confirmation, one enabled monitor per account, and rejection of duplicate endpoint/login registrations and credential reference reassignment, including disabled accounts. Observe the live pause for at least one full configured interval and verify the other monitor keeps running. |
| SC-002 | Independent worker, baseline boundary race, valid empty result, exact counts, both inboxes, and read-only protocol transcript. Stage both fixture messages after the baseline and before the next scan when expecting a single count-of-two alert. |
| SC-003 | PostgreSQL two-worker interleavings, crashes on each side of the cursor commit and Telegram intent, unknown commit, stale finalizers and immutable retry batches. |
| SC-004 | Denied access before either external call, wrong destination or account identity, invalid TLS, credential and content sentinel tests, and unchanged flags. |
| SC-005 | Durable sparse-window progress, bounded execution during a provider hang, account isolation, and approved reset without historical alerts. |
| Existing behavior | Upgrade from migration 0002 against seeded reminder data. Run the existing full QA harness and reminder regressions, including PostgreSQL integration. |

See [research](research.md), [data model](data-model.md), [contracts](contracts/monitoring.md)
and [validation quickstart](quickstart.md). The UID window and read deadline are approved
operational defaults. See the [verification record](quickstart.md#verification-record) for implementation evidence.
