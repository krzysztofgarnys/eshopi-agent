# Data Model: Secure Credential Store

| Record | Fields and invariants |
| --- | --- |
| IMAP account | Preserve UUID, alias, normalized host, effective port, protected exact username, enabled flag and authorization generation. Retain the existing unique constraint over host, port and username, including disabled and unimported accounts. Endpoint and username remain immutable for an account ID. Drop the legacy per-account credential reference after verified cutover. The bot sees task-management metadata only. |
| Credential | Unique owner tuple of integration and stable account UUID, envelope version, Fernet ciphertext and monotonic revision. The token contains the password and binding metadata for integration, account UUID, endpoint and revision. The username lives in the account row. |
| Key check | Singleton with a unique deployment challenge and authenticated Fernet key-check token. The verifier record is immutable after initialization. |
| Import status | Derive whether the account has an import from credential-row presence. Show the operator categorical missing, unreadable, ready, or migrated outcomes. No plaintext password staging records. |

## Field references

| Entity | Canonical field names |
| --- | --- |
| IMAP account | `email_accounts.id`, `email_accounts.alias`, `email_accounts.host`, `email_accounts.port`, `email_accounts.enabled`, `email_accounts.authorization_generation`, `email_accounts.login` |
| Credential | `credential_records.integration`, `credential_records.account_id`, `credential_records.envelope_version`, `credential_records.ciphertext`, `credential_records.revision` |
| Key check | `credential_key_checks.id`, `credential_key_checks.encryption_key_check`, `credential_key_checks.deployment_challenge` |

The protected username stays in `email_accounts.login` with the existing required
field and Feature 006 input validation. The existing `uq_email_account_address`
constraint covers `email_accounts.host`, `email_accounts.port` and
`email_accounts.login`. Host normalization and the default IMAP port remain part of
account input validation. Preserve the username exactly.

## Transactions

- Provision the account and ciphertext atomically. PostgreSQL arbitrates tuple and
  alias conflicts. Same-identity password replacement verifies the original identity
  before changing only the credential row and revision.
- Initialize the deployment verifier once on clean setup. If initialization races,
  validate the configured key against the committed record before any credential write.
  A missing verifier on an existing store or a mismatch fails closed.
- Before a read or write, verify the configured key. For a replacement, write a token
  with the next revision and require the previous revision in the update predicate.
  On conflict report a safe outcome and preserve the latest credentials.
- The worker compares the decrypted binding to the authorized immutable account and
  connection data. Hold credentials only for the authorized connection attempt and keep
  provider I/O outside the transaction. Preserve Feature 006 revocation semantics for
  work that already received an authorized read permit.
- In the migration window, keep the existing protected username and unique identity
  constraint. Guard cleanup on successful verification of imported records and explicit
  acceptance of any missing imports. A pending account keeps its unique tuple.
  Remove the legacy credential reference and old worker settings at cutover. Prevent
  mixed-version deployments.
