# Contract: Secure Credential Store

## Operator actions

| Action | Contract |
| --- | --- |
| Provision | Accept alias, host and optional port as ordinary arguments. Obtain username and password through masked or protected input. Preserve exact username spelling. Report only the safe alias and outcome. |
| Replace password | Resolve a stable account and verify its original username or equivalent established identity. Condition the write on the saved credential revision. Preserve its grant and cursor, and return a safe conflict for a stale update. Reject an endpoint or username change under the old identity. |
| Import legacy account | Match the saved identity, then encrypt the password from protected input. Can be repeated after interruption. An already imported account requires an explicit password replacement for any later change. |
| Back up and recover | Record the database backup identifier and protected reference for the original Fernet key. Keep a recoverable copy in independently protected key storage. Restore only into an isolated environment, verify the key and bindings locally, and fail closed on a missing or incorrect key. |

Reject missing, corrupt, or mismatched credentials before IMAP connection. Distinguish
actionable categories in diagnostics and omit payloads, username, password, and key values.

## Runtime access

Use a separate PostgreSQL role and secret environment for each component. The bot can
read its task data and safe account metadata, and run narrowly scoped locking reads in
its task transaction. The bot role has no username, encrypted password, or key-verifier
access. The LLM only sees the existing conversational interface and the tool schemas.
The worker uses a checked read permit and has read access to the authorized username,
ciphertext, and key.
Only authorized administrative processes initialize the deployment verifier and write credentials.
Both the worker and operator validate the configured key against the deployment verifier
before credential access.
