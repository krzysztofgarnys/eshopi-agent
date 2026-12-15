# Implementation Plan: Secure Credential Store

**Feature** 007 | **Spec** [Revised specification](spec.md)
**Status** Approved and implemented. Local QA passed. Confirmed and pending live checks are recorded in the [quickstart](quickstart.md#manual-smoke-tests).
**Workspace** `007-secure-credential-store` branch.

## Summary

Move IMAP passwords into a worker-only PostgreSQL credential store. Keep the existing
protected username field and composite unique constraint. Use one externally held
Fernet key, bind each token to its account and endpoint, and replace passwords
transactionally. Key rotation is deferred.

## Technical Context

| Area | Design |
| --- | --- |
| Runtime | Retain Python 3.13, SQLAlchemy, psycopg, Alembic, and PostgreSQL. Pin a compatible release of `cryptography` during implementation and update the uv lockfile. |
| Boundaries | The bot uses its own database role and sees the alias, account ID, enabled state, and authorization generation. Worker and operator roles receive only the database and external key access required for their jobs. |
| Private store | Versioned Fernet envelope bound to account, endpoint and revision. The worker verifies scope before lookup and validates binding before opening IMAP. |
| Uniqueness | Retain the Feature 006 PostgreSQL constraint on normalized host, effective port and exact case-sensitive username. It applies to disabled and pending accounts as well. |
| Key custody | Validate the deployment Fernet key against a stored verifier. Back it up separately from PostgreSQL and verify an isolated restore with the original key. |
| Migration | Additive schema, operator backfill and import, then explicit cleanup. Use a coordinated maintenance window for cutover and keep provider I/O outside database transactions. |
| Verification | Existing QA and PostgreSQL integration harness. Use generated test keys, isolated roles, two account fixtures, forced interruptions, and concurrent writers. |

## Constitution Check

| Principles | Design check |
| --- | --- |
| I–II | One existing database, one crypto library, and one credential-store boundary. The bot, scheduler, and network adapter remain independently testable. |
| III–IV | The validation matrix covers binding, availability, access denial, password updates, migration, and key recovery. |
| V–VI | Protected operator workflows and separate key custody. Account authorization precedes credential retrieval. |
| VII–VIII | Preserve existing monitor state. Commit provisioning atomically, fence concurrent writes, and log categorical outcomes only. |
| IX–X | Update deployment documentation and validate operator steps. Implementation requires explicit authorization after plan review. |

## Project Structure

| Location | Responsibility |
| --- | --- |
| `src/eshopi_agent/shared/` | Credential value contracts and storage mappings shared by authorized components. Keep crypto and plaintext credential interfaces out of bot imports. |
| `src/eshopi_agent/worker/` | Fernet store, operator commands, legacy import, password replacement, and credential lookup using the existing read permit. |
| `src/eshopi_agent/bot/` | Metadata-only account queries and narrowly scoped locking reads for task confirmation and lifecycle. |
| `alembic/versions/` | Additive schema and gated cleanup. Preserve existing IDs and state. Deployment grants are tested with isolated non-owner roles. |
| `tests/` | Crypto unit tests, PostgreSQL privilege, uniqueness, concurrent updates, migration, and recovery tests, and existing monitoring regressions. |

## Execution Flow

1. **Provision.** Reuse Feature 006 endpoint normalization and preserve the exact
   username. Obtain both sign-in fields through protected input. Validate the Fernet
   key, then atomically save the account and its bound encrypted password. PostgreSQL
   rejects duplicate endpoints and usernames through the existing composite constraint.
2. **Read.** Check the Feature 006 read permit before loading the private account
   fields. Validate the deployment key, decrypt the bound password and check its
   integration, account ID, endpoint and revision. Take the username from the same
   authorized account row. Missing or invalid data produces a safe status and no
   IMAP connection. Keep the existing transport boundary.
3. **Replace a password.** Verify the current account identity, key and record binding.
   Write encrypted password data with the next revision if the previous revision
   still matches. Leave account and monitor state intact and report stale writes safely.
4. **Migrate.** Stop old writers and the old worker. Keep the existing username column,
   composite constraint, account IDs, grants, schedules, cursors and delivery history.
   Import passwords through operator-only input and verify imported records before
   removing the legacy credential reference and environment settings. Pending imports
   keep their identity reservation and cannot connect. Avoid plaintext password
   exports, staging records, argument values, diagnostic SQL parameters and file transfers.
5. **Recover.** Restore the database snapshot in isolation and supply the original
   Fernet key from separate protected storage. Verify the key and record bindings
   locally. Track the backup identifier and protected key reference in a nonsecret inventory.

## Verification

| Acceptance | Evidence to collect |
| --- | --- |
| SC-001 | Restart two authorized monitors using stored credentials and no legacy password inputs. Verify exact usernames through an authorized connection and zero plaintext password sentinels in PostgreSQL. |
| SC-002 | Test bot role denial on usernames, encrypted passwords and the verifier. Exercise cross-account token and endpoint substitution, missing key, corrupt payloads and safe diagnostics. |
| SC-003 | Restore an isolated snapshot using the original key. Repeat with a missing or incorrect key and verify zero accepted reads, writes, or IMAP calls. |
| SC-004 | Upgrade Feature 006 fixtures with enabled, disabled, and unimported accounts. Confirm authorization and cursor continuity. Check for plaintext passwords in new persistence and sensitive values in output, including interrupted and rejected imports. |
| SC-005 | Test password replacement, rejected updates, concurrent stale-write conflicts, preservation of monitor state, and simultaneous duplicate provisioning with host normalization, default port, and case-sensitive usernames. |

See the [research notes](research.md), [data model](data-model.md),
[operator contract](contracts/credential-store.md), and [validation quickstart](quickstart.md).
