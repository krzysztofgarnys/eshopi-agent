# Research: Email Integration

## Read-only access and bounded execution

**Decision** Use Python's standard-library IMAP client with an explicit validating TLS
context, direct TLS (port 993 by default), and a verified read-only `EXAMINE INBOX`.
Use bounded `UID FETCH <low>:<high> (UID)` for identifiers only. No flags, headers,
bodies, or attachments are requested. Close the session by logout or disconnect.
Disable protocol debug output and TLS key logging.

**Rationale** A fixed TLS and mailbox path keeps access narrow. A UID-only fetch with
a tagged success and no in-range results can represent a genuinely empty window.
Require bounded responses and fail closed on truncated, malformed, or ambiguous
results. Discard recognized unsolicited responses without persisting their contents.
[Python IMAP](https://docs.python.org/3.13/library/imaplib.html#imaplib.IMAP4_SSL) ·
[Python TLS](https://docs.python.org/3.13/library/ssl.html#ssl.create_default_context) ·
[Implicit TLS for IMAP](https://www.rfc-editor.org/rfc/rfc8314.html#section-3.2) ·
[IMAP EXAMINE and UID](https://www.rfc-editor.org/rfc/rfc9051.html#section-6.3.3) ·
[IMAP UID command](https://www.rfc-editor.org/rfc/rfc9051.html#section-6.4.8)

**Alternatives considered** STARTTLS adds negotiation paths. UID SEARCH is viable,
but needs compatible SEARCH and ESEARCH handling. A short-lived IMAP subprocess
with a timeout and kill/reap is preferred to relying on cancellation of a blocking
thread. Keep it under the worker's existing per-process concurrency budget and pass
secrets by private stdin, without inherited application secrets or provider stderr.
Use bounded reads and backstop the network deadline with parent timeout. Process
startup itself may be uninterruptible on some hosts, and a late child result must
never outlive its claim. [Python subprocess timeout](https://docs.python.org/3.13/library/subprocess.html#subprocess.run)

## Synchronization and deduplication

**Decision** Use `(account ID, INBOX, UIDVALIDITY, UID)` at the discovery boundary.
Record first `scanned_through = UIDNEXT - 1`. Subsequently enumerate the closed
numeric interval from `scanned_through + 1` to the lower of `UIDNEXT - 1` and the
window ceiling. Require a completed response before advancing across an empty or
sparse interval. A changed namespace or regressed cursor triggers review.

**Rationale** UIDs need a mailbox namespace and can contain gaps. Freezing the
upper bound leaves later arrivals for a subsequent run. Commit cursor and batch
together under the claim and cursor revision, and finish any pending batch before
scanning another interval. Sparse UIDs can delay newer alerts by several intervals.
[IMAP message identifiers](https://www.rfc-editor.org/rfc/rfc9051.html#section-2.3.1.1)

**Alternatives considered** Sequence numbers and unread status cannot serve as new-mail
identity. Unbounded enumeration defeats the recovery limit. A permanent per-message
ledger is unnecessary with nonoverlapping committed ranges and one pending batch per
monitor. Keep exact UID membership only while needed for pending delivery. A future
classification feature can reuse typed references and separately authorize fetching
selected messages, with its own progress, permission and retention policy.

## Coordination, credentials and recovery

**Decision** Use existing PostgreSQL occurrence claims, a partial unique index for
enabled monitors per account, and a separate read stage before Telegram intent.
Reuse Feature 005's Telegram delivery policy and keep durable batch identity across
attempts. Provision connection metadata and opaque secret references outside chat.
Use database uniqueness for both the normalized endpoint and exact login tuple and
the canonical credential reference across all accounts. The
[data model](data-model.md#account-identity-and-credential-ownership) defines both keys.

**Rationale** A read outage is recoverable without a Telegram attempt. A durably
confirmed send cannot be repeated. When Telegram may have accepted an unacknowledged
request, missing local acknowledgment does not prove non-delivery. Existing provider
outcome handling and an operator hold preserve this distinction.
[PostgreSQL locking](https://www.postgresql.org/docs/18/sql-select.html#SQL-FOR-UPDATE-SHARE) ·
[Partial unique indexes](https://www.postgresql.org/docs/18/indexes-partial.html#INDEXES-PARTIAL-EX3) ·
[Telegram sendMessage](https://core.telegram.org/bots/api#sendmessage)

**Alternatives considered** A broker or separate sender introduces another queue and
duplicates current ownership logic. Store secret references in the database
and use protected worker-provisioned secrets. A credential vault integration
or OAuth flow can be evaluated when required by deployment or a target provider.
