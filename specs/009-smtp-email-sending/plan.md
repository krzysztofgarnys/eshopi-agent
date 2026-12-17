# Implementation Plan: SMTP Email Sending

**Branch** `009-smtp-email-sending` | **Date** 2026-12-17 | **Specification** [spec.md](spec.md)

**Review status** — Specification approved with Telegram status lookup. Technical plan and implementation approved, including the explicit shared credential replacement decision.

## Summary

Add two tools to the existing registry. `send_email` prepares a signed one-time preview and
queues only after direct confirmation. `email_delivery_status` reads an owner's job by
reference in the originating private Telegram chat. PostgreSQL records the approved job,
short-lived message data, and attempts. The worker submits through the configured SMTP
profile and records acceptance, known failure, or uncertainty.

## Technical Context

| Area | Decision |
|---|---|
| Runtime | Python 3.13, the existing Telegram bot and independent worker, and the Credential Operator CLI. |
| Dependencies | Reuse SQLAlchemy, Alembic, Pydantic, Fernet and OpenAI tool registration. Use standard-library `smtplib`, `email` and `ssl`. |
| Storage | Add sender profiles, outbound jobs, temporary payloads and attempts in PostgreSQL. Reuse `credential_records`, the existing key verifier and mutation receipts. |
| Worker bounds | One SMTP subprocess per worker iteration. Use indexed batches of at most 50 for recovery and expiry. Use a 30-second monotonic transport budget with per-operation timeouts and a fenced 45-second claim. An expired 15-minute job can no longer receive a submission permit. |
| Scope | One to five explicit To recipients, plain text, one-time sends, and status by exact UUID. No broker, schema inference from model output, or external network traffic during default QA. |
| Testing | Locked QA, unit and PostgreSQL integration tests, controlled SMTP transport fixtures, and separate operator-run live verification. |

## Constitution Check

| Principle | Design before and after Phase 1 |
|---|---|
| I–II | Keep SMTP behind a narrow adapter in the worker. Reuse the tool, credential, confirmation, and PostgreSQL patterns. Keep one-time SMTP state separate from recurring task schedules and grants. |
| III, IX–X | The specification now includes the approved status read. Keep upgrade and operator instructions with the feature and retain human approval before tasks, implementation, and merge. |
| IV | Tests exercise role denials, confirmation replay, exact content, profile revocation, stale claims, partial recipient rejection, and lost final replies. Live results remain separate. |
| V–VI | Only the operator provisions endpoints and credentials. Only the worker gets SMTP credentials from the store for delivery. Scope checks precede external use and the final submission permit. The status tool has no write or confirmation path. |
| VII–VIII | Persist a fenced submission permit before DATA, recover only pre-permit work, and record safe lifecycle and attempt evidence. Unknown acceptance requires review. |

Post-design review found no unresolved constitution violations. Provider acceptance and the
last-mile delivery outcome remain separate status concepts. No anticipated complexity
exceptions.

## Project Structure

### Documentation

- [Research and decisions](research.md)
- [Data model and role grants](data-model.md)
- [Tool, CLI, and worker contracts](contracts/smtp-email-sending.md)
- [Validation quickstart](quickstart.md)

### Source code

- `eshopi_agent.bot`: extend the registry and confirmation workflow with the SMTP proposal,
  receipt-backed queueing, and metadata-only status lookup.
- `eshopi_agent.worker`: extend the Credential Operator and credential-store workflow.
  Guard independent replacement commands under the account lock. The shared command
  validates both endpoints before committing both credential revisions and the SMTP
  profile revision together. Add the SMTP adapter and a one-time job service to the existing worker loop.
- `eshopi_agent.shared`: add narrowly scoped outbound records and validation shared across
  the bot and worker. Retain the current task and mailbox interfaces.
- `alembic/versions` and `docs/credential-store-grants.sql`: add schema and least-privilege
  privileges. Existing IMAP credential envelopes require no rewrite.
- `tests/`: add mocked Telegram/SMTP coverage and PostgreSQL role and concurrency
  tests using the existing disposable fixtures.

## Execution and Deployability

1. Ask the model to interpret the send preamble, keeping the explicitly delimited body
   local. Validate all addresses and the subject against literal user input. Display a
   full readable signed preview. The confirmation envelope binds its complete values,
   stable sender account and profile revision, actor, chat, bot, and original request.
2. On direct confirmation, recheck the profile and commit the receipt, job, and payload
   together. An ambiguous database commit requires a scoped lookup of the exact job before
   reporting it queued. The UUID in the receipt response is the status lookup reference.
3. Alternate bounded SMTP work with the existing scheduled worker loop. Claim due work
   through PostgreSQL and fence all updates with claim tokens. Do the SMTP connection and
   envelope checks outside transactions. After every approved recipient is accepted, acquire
   one durable DATA permit after rechecking account, profile and claim under lock. Only the
   permitted subprocess can send DATA. Account change before that gate blocks the send.
4. Save the outcome and remove payload in one transaction on terminal settlement. Recover an
   expired pre-permit claim only while eligible. After the permit a lost or unverifiable
   final response becomes uncertain and cannot be replayed. A verified SMTP acceptance is
   recorded independently of a later teardown error.
5. The status tool looks up the literal reference using the existing authorized context and
   returns only status, timestamps and a safe reason. Queue/list status does not perform
   verification over SMTP or the mailbox. Existing deployments apply the migration and
   updated role grants before starting the new feature. SMTP remains inert until configured.

## Verification Strategy

| Coverage | Planned evidence |
|---|---|
| Exact review and authorization | Tamper, expiry, forwarded replies, wrong private chat, cross-bot lookup, unauthorized actor, false claim of queue success, duplicate confirmation, strict input parsing, and invisible/header controls. |
| Credentials and roles | Shared versus separate provisioning and replacement, rebind to verified endpoint, failed update rollback, protocol mismatch denies decryption, Bot metadata access and payload/credential/protected-column denials. |
| Dispatch and durability | Concurrent claims and permits, account disable/rotation races, stale finalizers, bounded expiry and payload removal, restart before permit, final response lost after permit, and safe commit recovery. |
| SMTP transport | Certificate chain and hostname checks, mandatory STARTTLS and post-upgrade EHLO, authentication-only verification, all-recipient gate, exact MIME body, known rejection, lost final reply, and successful DATA followed by QUIT failure. |
| Live | One disposable send for each TLS mode, two credential modes, queued and accepted Telegram lookup, plus IMAP compatibility. Uncertain delivery and races remain deterministic fixture tests. |

## Complexity Tracking

No exceptions proposed. The deliberate extra separation is the short-lived payload table,
which keeps normal status reads outside recipient, subject, and body privileges.
