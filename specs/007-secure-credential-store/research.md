# Research: Secure Credential Store

## Encrypted passwords and account binding

Use Fernet for a versioned password envelope with authenticated binding metadata:
integration, account UUID, canonical host and port, and credential revision. Store
the username in the account row and load it with the password only for an authorized
read. Account UUIDs remain tied to the same endpoint and username. Verify each binding
field after decryption. This detects a token copied across accounts, even when those
accounts share the same deployment key. Full database rollback, privileged alteration
of the protected account row, or key compromise exceeds this check.
[Fernet API](https://cryptography.io/en/stable/fernet/)

## Duplicate account detection

Retain the existing PostgreSQL unique constraint over host, port and username.
Normalize host and resolve the effective port using the Feature 006 rules. Preserve
the username exactly, including case. The constraint includes disabled and unimported
accounts and resolves concurrent duplicate registrations before either can partially
persist. Separate aliases still have their own uniqueness rule. Distinct endpoint
names that reach the same mailbox remain outside duplicate detection.
[PostgreSQL constraints](https://www.postgresql.org/docs/18/ddl-constraints.html)

## Key custody, cutover, and privileges

Keep one deployment Fernet key in external protected storage. A stored verifier
catches key misconfiguration before credential reads or writes. Back up the key
separately and test a restore in isolation. Keep key rotation deferred.

Guard password replacement by the expected credential revision so a stale writer
cannot overwrite a committed update.

Use distinct PostgreSQL service privileges. Replace the bot's direct account row-lock
queries with a narrow metadata function that acquires the required lock inside the
existing task transaction. Make the function owner a minimal-privilege non-login role,
fully qualify referenced objects, set a safe search path, revoke public execution, and
grant execution only to the bot role. Test the actual grants against a non-owner session.
[PostgreSQL privileges](https://www.postgresql.org/docs/18/ddl-priv.html) ·
[Secure function creation](https://www.postgresql.org/docs/18/sql-createfunction.html#SQL-CREATEFUNCTION-SECURITY)

Use additive setup and explicit cleanup within a maintenance window. Keep the existing
protected username column and composite constraint, including accounts with no imported
password. After verifying imports, remove the legacy credential reference and worker
settings. Require authorized operator access to snapshots and WAL that contain
protected account fields.
[PostgreSQL WAL archiving](https://www.postgresql.org/docs/18/continuous-archiving.html)

Keep the existing worker-to-IMAP subprocess channel for the selected credential and
its allowlisted environment. Keep keys out of the child process. The worker must
avoid loading unrelated credentials to scan arbitrary notification text.
