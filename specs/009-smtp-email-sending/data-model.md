# Data model: SMTP Email Sending

## Sender profile and reusable credentials

| Record | Keys and fields | Invariants |
|---|---|---|
| `email_smtp_profiles` | `account_id` as primary key and existing account reference, normalized host, port, TLS mode, configured From address, protected SMTP login, credential mode, enabled flag, monotonic profile revision | At most one SMTP profile per email account. SMTP enablement is independent of IMAP. Global account disable applies to both. Endpoint, sender, login, TLS mode, enabled state, or credential changes advance the profile revision. Existing accounts start without a profile. |
| Existing `credential_records` | Existing composite identity `(integration, account_id)`, envelope version, revision and ciphertext | SMTP rows use `integration = smtp`. Independently verify account, protocol, normalized host, port, and revision before use. In shared mode save separately bound ciphertext for each protocol. Existing IMAP ciphertext format and key verifier stay in place. |

Under the common account-row lock, the Credential Operator verifies the original records and
uses a compare-and-set against current revisions. A candidate endpoint and credential can
be verified outside the lock. Commit only after confirming the verified snapshot is still
current. Rebinding verifies the old envelope using the old endpoint, then creates a fresh
envelope for the new endpoint. TLS or login edits likewise require verification and a new
profile revision. A shared password change replaces the two independently encrypted
rows in one transaction. Changes to the SMTP profile leave the existing IMAP synchronization
cursor and grants intact. Changing a shared credential only changes the credential material
and SMTP revision. Changing or disabling the overall account follows existing generation rules.

## Outbound job records

| Record | Keys and fields | Invariants |
|---|---|---|
| `outbound_email_jobs` | Random UUID, unique original receipt key, actor/chat/bot IDs, account ID, approved account generation and SMTP profile/credential revisions, state, safe reason, created/eligible-until/updated/settled timestamps, claim token and lease while live | One job per original mutation receipt. Owner scope and approval fields are immutable. Lookup by reference always includes actor, chat and bot. Claim and permit must compare the original approved profile against current state. |
| `outbound_email_payloads` | Job UUID as primary key, exact From address, ordered validated To addresses, subject, body | A job and payload are created atomically with the mutation receipt. The payload is required for eligibility and is deleted in the same transaction that settles or expires a job. No payload reads from Telegram status. |
| `outbound_email_attempts` | Job UUID and attempt number as key, claim identity, phase, start and finish timestamps, nullable permit timestamp, sanitized result code | One durable DATA permit for a job across all attempts. A partial unique index on job identity where the permit exists enforces it. Expired pre-permit attempts are recorded as interrupted. No retry after definitive SMTP failure or uncertain submission. No provider text or message fields. |

Use an eligibility index on queued and claimed jobs and a lease index for claimed and permitted
jobs. Use PostgreSQL time for expiry and fencing, checking the lease and approved 15-minute
validity window before both connection preparation and issuing the DATA permit.
Use a bounded expiry batch and lock rows using `FOR UPDATE SKIP LOCKED` where claiming.
Preserve the unique DATA permit and terminal evidence after payload cleanup. Keep attempt
history interpretable via job reference, actor and operation timestamps. Leave audit metadata
without automatic deletion in this change, consistent with existing scheduler history.

## State transitions

| From | To | Condition |
|---|---|---|
| No job | Queued | Verified confirmation, current profile, and durable transaction with receipt and payload. |
| Queued | In progress | Worker claims nonexpired job for its actor and bot. The existing private-chat ID comes from the signed approval. |
| In progress | Queued | Expired pre-permit claim while still eligible. Close the prior attempt, keep the same job, and use a new fence. |
| Queued or in progress | Expired or revoked | Deadline elapsed or current account/profile/credential scope no longer matches. No DATA permit exists. |
| In progress | Definitively failed | Proven pre-DATA failure, including refusal of any recipient. |
| In progress | DATA permitted | All recipients accepted, no prior permit, valid claim and eligible sender under the account-first lock order. |
| DATA permitted | Accepted by SMTP, definitively failed, or uncertain | Valid final 250, explicit SMTP rejection, or unknown result respectively. Recovery with a durable permit and no verified final result settles uncertain. |

A timed-out permit commit may be treated as granted only after its exact job/attempt fence
and live validity are re-read and verified. A new process recovering a permit never sends
from it. An ambiguous settlement checks durable status; when evidence is unavailable it
must preserve the permit and let recovery mark uncertainty. Kill and reap the old transport
before closing local work. No connection or external I/O occurs while holding database locks.

## Role access

| Role | Required new access |
|---|---|
| Bot | Read only eligible sender display and revision metadata. Insert confirmed job and payload columns and use the existing receipt. Read only the job identity, scope predicates and status projection columns needed for scoped lookup. No payload SELECT or attempt SELECT. No SMTP login, ciphertext or key verifier access. |
| Worker | Read SMTP profile and endpoint-bound credentials, read/delete temporary payload, and create/update jobs and attempts as required for claims and outcomes. No credential provisioning writes. |
| Credential Operator | Manage and verify SMTP profiles and credential rows using existing protected inputs and the external key. No outbound payload or status access needed. |
| Migration administrator | Apply schema and grants using the existing administrative procedure. Never use as a runtime role. |

Use explicit metadata columns for SQLAlchemy INSERT RETURNING and status reads. Keep
the worker's protected credential key external. The payload is short-lived sensitive data
in PostgreSQL and accessible only to its authorized processing path. Apply existing
access-restricted database and backup handling, including disabled bind-value logging.
Terminal payload cleanup applies to the live database. If the worker was down during
expiry, overdue records are ineligible immediately and cleanup runs on recovery.
