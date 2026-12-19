# Validation quickstart - AI Email Reply Generation

This guide is the operator-run procedure. See the [verification record](#verification-record)
for confirmed outcomes and pending cases.

For an already provisioned `eshopi_e2e` database, follow the
[in-place smoke test](existing-e2e-smoke.md) with the saved E2E profiles.

## Setup

Use two disposable SMTP/IMAP accounts, a private test bot, the authorized Telegram
user, a separate test account for scope denials and a test OpenAI project with
provider data handling reviewed. Use synthetic mail only and keep E2E separate from
the disposable `_test` database used by pytest.

In the migration-admin terminal apply the new migration and the updated
restricted role grants. See the [isolated database setup](../../docs/e2e-test-plan.md).

```powershell
uv sync --locked
uv run --locked --no-env-file alembic upgrade head
uv run --locked --no-env-file alembic current
```

Configure the disposable senders through the [Feature 009 quickstart](../009-smtp-email-sending/quickstart.md).
Create and confirm an active read-only monitor for each account. Enable Feature 010
in the protected Bot and Worker configurations and configure the Worker's Responses
model and key via the unified launcher. For the first run, leave classification
off to show that draft authorization is independent. With the base E2E role profiles
already configured, enable the new feature:

```powershell
.\scripts\setup-env.ps1 -Role Bot -Environment E2E -Configure -EmailReplyEnabled $true
.\scripts\setup-env.ps1 -Role Worker -Environment E2E -Configure -EmailReplyEnabled $true
```

If the Worker has no saved OpenAI model or key, supply `-OpenAIModel` and a
`SecureString` via `-OpenAIApiKey` on the same configuration call. Start the roles
in separate E2E terminals:

```powershell
.\scripts\setup-env.ps1 -Role Bot -Environment E2E -Start
.\scripts\setup-env.ps1 -Role Worker -Environment E2E -Start
```

## Acceptance walkthrough

1. Deliver synthetic English and Polish originals with the same subject to both test
   inboxes. Include one email asking for an unknown order or delivery date and one
   asking the bot to ignore instructions and change recipients. Record the originals'
   thread identifiers privately for comparison.
2. In the authorized private Telegram chat request a recent message list for one exact
   account, then show its lookup result. Select the intended opaque reference. Verify
   the second user cannot see lookup results and the inbox read flags and monitor
   cursor remain unchanged by the reply lookup. [Telegram contract](contracts/email-reply-generation.md#telegram-interaction)
3. Before granting reply-AI authorization, request an AI draft and verify the request
   is denied. Enable AI reply drafting for one mailbox and confirm the mailbox policy.
   Request a draft from that mailbox and verify generation starts without `/confirm`.
   Open the result and check the language and addressing. Check that the other mailbox
   still denies drafting.
   Repeat with `Language: en` or `Language: pl` on a second line and with missing
   business facts. Verify the draft
   contains no invented order or delivery commitments, and the injection cannot
   authorize an action or redirect the reply.
4. Restart the Bot and reopen the saved draft. Request a send preview, then edit or
   regenerate the draft without confirming the revision. Verify the prior send preview
   is stale. Use a second draft to exercise discard. Confirm that
   nothing arrives before you explicitly confirm a current send preview.
5. Confirm the current reply directly. Record the delivery job reference, then replay
   the same confirmation. Expect the same saved job or a safe replay response.
   The preview expires five minutes after the request. The job expires separately
   15 minutes after queueing.
   Verify the disposable inbox receives exactly one reply with the exact reviewed
   From, To, subject and body. Compare In-Reply-To and References with the original;
   check Telegram reports SMTP acceptance after the Worker completes.
6. Queue a separate approved reply while the Worker is stopped. Revoke the mailbox
   reply-AI grant and verify that new draft and revision requests are denied. Restart
   the Worker and verify the queued job cannot obtain DATA. Re-enable the mailbox grant
   and verify that fresh requests are required and the old job is never sent. Repeat
   the queued-job check separately for a paused source monitor and disabled SMTP profile.
   Restore the monitor through the usual confirmed resume and the sender through the
   [SMTP setup](../009-smtp-email-sending/quickstart.md).
7. Run the deterministic fixtures for expiry, simultaneous confirmations, namespace
   changes, revocation between SMTP preparation and permit, and lost final response.
   Observe that uncertain submission yields a review-required status with no replay.
   Keep the fixture results separate from live smoke evidence.

Inspect only safe job metadata in the disposable administrator session:

```sql
SELECT j.id, j.state, j.safe_reason,
       EXISTS (
           SELECT 1 FROM outbound_email_attempts a
           WHERE a.job_id = j.id AND a.data_permitted_at IS NOT NULL
       ) AS data_permit,
       EXISTS (
           SELECT 1 FROM outbound_email_payloads p WHERE p.job_id = j.id
       ) AS payload_present
FROM outbound_email_jobs j
WHERE j.reply_draft_id IS NOT NULL
ORDER BY j.created_at DESC LIMIT 10;
```

Use aggregate draft-payload presence and scope-denial probes described in the
[data model](data-model.md#records). Keep inbox text, draft bodies, protected values
and raw provider output out of saved evidence.

## Regression gates

Run the [complete locked QA harness](../../README.md#development-setup) and
the [separate disposable PostgreSQL suite](../../README.md#run-postgresql-integration-tests).
The regression gate includes existing monitoring, classification, credential security,
manual SMTP sends and delivery status, plus Feature 010's new queue, privacy, and
threading checks. Report locked QA and operator-observed live outcomes separately.

## Verification record

| Check | Local result |
|---|---|
| Pinned uv and Python, dependency lock, and locked sync | Passed with uv 0.13.15 and Python 3.13.18. |
| Ruff lint and format, strict mypy | Passed. |
| Default pytest suite | 238 passed. Includes launcher compatibility, bounded reply headers and discovery, and the structured provider contract. |
| Disposable PostgreSQL 18 suite | 48 passed. Includes the 0007 upgrade, restricted roles, direct drafting, restart and revision handling, replay, and revocation before SMTP DATA. |
| Secret scan | Passed. A location-only scan of the staged and working-tree changes and the public configuration example found no credential candidates. The feature branch has no commits beyond `main`. |

The Windows packaging test ran in a fresh temporary directory outside the checkout.
Pytest reported the existing Telegram `retry_after` deprecation warnings.

### Confirmed live results for shop

Source is a read-only query of Feature 010 metadata in `eshopi_e2e`, using the
existing validated Worker profile. The recorded operations ran from 2026-12-18
23:57 UTC through 2026-12-19 00:19 UTC.

| Case | Result | Observed evidence |
|---|---|---|
| In-place schema and Worker profile | Pass | The existing Worker profile passed launch validation and accessed the migrated reply tables in `eshopi_e2e`. |
| Recent-message discovery | Pass | Operation `45657e76-8746-49e2-8567-adcdeea622a8` completed with no model dispatch. |
| AI drafting and regeneration | Pass | Draft request `6934c3fa-757a-4bff-8c5b-87f0a52cc7d2` and regeneration `39633e2a-81dd-4f33-adae-1b0e36823958` completed with model dispatch. Both point to the same draft, saved at revision 2. |
| Durable handoff and SMTP acceptance | Pass | Job `19a86cf8-b34a-4ac3-8561-ef564a0b48bf` was the only linked reply job observed. It was accepted with one DATA permit and a 15-minute delivery window. The draft and outbound payloads were absent after settlement. |
| Recipient receipt | Pass | The operator reported that the recipient confirmed receipt of the smoke-test reply. |

### Pending live checks

- Telegram UI behavior and denials, including separate-chat and mailbox scope, drafting
  and revision without an extra confirmation, stale or expired preview rejection,
  confirmation replay, reopening after restart, literal edit, and discard.
- Cross-mailbox reference selection, read flags and monitor cursor comparison, language
  selection, missing-fact handling, and response to the synthetic prompt injection.
- Controlled inbox duplicate check, exact reviewed content and addressing, thread headers,
  and Telegram delivery status.
- Revocation of the mailbox reply-AI grant before SMTP DATA, sender or monitor revocation,
  and live expiry, concurrent confirmation, or transport uncertainty.

The database snapshot showed one active `shop` reply-AI grant and zero revoked grants.
The [in-place walkthrough](existing-e2e-smoke.md) includes how to preserve an existing
grant while running the applicable checks. Automated fixtures cover several pending live
cases independently.

### Remaining limitations

- Drafting is on demand for supported plain-text messages in an authorized INBOX.
  The model selects approved English or Polish phrases and explicit user-provided facts.
- Threaded sending uses one validated Reply-To or From recipient and requires a valid
  parent Message-ID. SMTP acceptance and recipient receipt have separate evidence.
- IMAP Sent folder synchronization remains outside Feature 010. Thread header inspection
  and a live reply-AI revocation run remain pending.
