# Validation Quickstart - Conversational Context and Automatic Result Delivery

For a one-email happy path against the saved E2E profiles, use the
[minimal in-place smoke test](existing-e2e-smoke.md).

## Setup

Use the [Feature 010 in-place E2E runbook](../010-ai-email-reply-generation/existing-e2e-smoke.md)
for the isolated `eshopi_e2e` server, saved profiles, administrator migration commands
and restricted role grants. Apply the migration and revised grants as administrator
and expect `0009_conversational_replies (head)` before starting the updated roles.
Use synthetic mail, approved test
provider settings and a recipient inbox you control.

Before changing the feature flag, record its prior effective value in the Bot's
protected E2E profile so you can restore it after the smoke test.

```powershell
$botSettingsPath = Join-Path $env:LOCALAPPDATA 'eshopi-agent\launch\e2e\bot\settings.json'
$previousConversationalReplies = (Get-Content -LiteralPath $botSettingsPath -Raw |
    ConvertFrom-Json).ConversationalRepliesEnabled -eq $true
```

With the previously validated Bot and Worker profiles and Feature 010 enabled,
set the new protected Bot flag and start the roles in separate terminals.

```powershell
.\scripts\setup-env.ps1 -Role Bot -Environment E2E -Configure -ConversationalRepliesEnabled $true
.\scripts\setup-env.ps1 -Role Bot -Environment E2E -ValidateOnly
.\scripts\setup-env.ps1 -Role Bot -Environment E2E -Start
```

```powershell
.\scripts\setup-env.ps1 -Role Worker -Environment E2E -Start
```

Keep a second test Telegram account for denial checks. Follow the runbook to enable
the explicit reply-AI grant for the test mailbox as needed. Preserve existing
accounts and credentials.

## Acceptance walkthrough

1. Send same-subject synthetic originals to two authorized test inboxes. Request
   each list using the [documented interaction forms](contracts/telegram-replies.md#text-and-buttons).
   Wait without sending a lookup command. Verify a separate, automatically delivered
   result for each mailbox, stable ordering, and correct operation association when
   results finish out of order.
2. Reply to one result with `Reply to the first email` and wait for the draft result.
   Verify that an unanchored ordinal with multiple plausible lists requests a choice.
   Check a foreign account or test group cannot act on a copied result or button.
   Repeat the positive flow in Polish using `Odpisz na pierwszy e-mail`.
3. Use a valid draft with an optional courtesy paragraph and substantive text.
   Restart the Bot. Open the draft through `Show the latest reply` or
   `Pokaż ostatnią odpowiedź`. Use **Revise** and request `Make it shorter`
   or `Skróć tę odpowiedź`. Verify substantive text remains. Try a previously
   displayed control and expect a stale response or a fresh selection prompt.
4. Open a send preview through **Send**. Verify there is no queued job. Change
   the draft, try the old preview, and verify rejection. Request a fresh preview and
   directly reply with `/confirm`. Replay the confirmation. Observe the terminal
   delivery notice without polling. Verify one delivery and inspect the recipient's
   reviewed content and reply headers using the Feature 010 runbook.
5. On a separate draft, use **Discard**, confirm, and verify the draft can no longer
   be sent. Exercise revocation on a mailbox grant created for this smoke test.
   Keep any pre-existing grant in place and leave this case pending if there is no
   suitable test grant.
   - To verify a revoked drafting request, stop the Worker, request a draft in
     Telegram, send `Disable AI reply drafting for shop` using the test alias, and
     directly reply `/confirm` to the policy preview. Restart the Worker. Expect a
     content-free notice without an email address, original subject or draft.
   - To verify a queued email is blocked, enable a fresh test grant and generate a
     new draft. Stop the Worker, request the send preview and directly confirm it.
     Disable the test grant and directly confirm the policy preview, then restart
     the Worker within the queued job's deadline. Expect no recipient delivery and
     verify zero DATA permits in the SQL query below.
6. Exercise a controlled failed operation and verify one safe, localized notice with
   no provider details. Use deterministic integration fixtures for concurrent claims,
   uncertain Telegram acknowledgements and crashes at the dispatch fence. Record a
   live outage result only if independently observed.

## Database verification and restoration

In the same administrator psql session used by the Feature 010 runbook, read only
the scoped result metadata. Filter by the UTC start time of the smoke run.

```sql
\set started_utc REPLACE_WITH_UTC_TIMESTAMP
SELECT n.source_kind, n.source_id, n.state, n.safe_reason, n.locale,
       n.dispatch_at IS NOT NULL AS post_fenced,
       v.message_id IS NOT NULL AS chat_message_verified,
       o.state AS operation_state, o.result_draft_revision,
       j.state AS email_delivery_state,
       (SELECT count(*) FROM outbound_email_attempts a
        WHERE a.job_id = j.id AND a.data_permitted_at IS NOT NULL) AS smtp_data_permits
FROM public.result_notifications n
LEFT JOIN public.conversation_views v ON v.id = n.view_id
LEFT JOIN public.email_reply_operations o
       ON n.source_kind = 'reply_operation' AND o.id = n.source_id
LEFT JOIN public.outbound_email_jobs j
       ON n.source_kind = 'reply_delivery' AND j.id = n.source_id
WHERE n.created_at >= :'started_utc'::timestamptz
ORDER BY n.created_at, n.id;
```

Expect one row per enrolled source, a post fence for every delivered notice and a
message binding for delivered notices that include controls. The completed reply
job should have one DATA permit. For revoked jobs before SMTP submission, expect
zero DATA permits. A terminal notice whose state is `uncertain` must not repost.
Use `Check the delivery status` or `Sprawdź status wysyłki` with the reply still in
focus to request its saved status explicitly.

Stop the Bot with Ctrl+C and restore the previously recorded flag from the same
PowerShell terminal. Leave the additive schema, protected credentials and historical
records in place.

```powershell
.\scripts\setup-env.ps1 -Role Bot -Environment E2E -Configure -ConversationalRepliesEnabled $previousConversationalReplies
.\scripts\setup-env.ps1 -Role Bot -Environment E2E -ValidateOnly
```

## Regression gates

Run the [complete pinned QA harness](../../README.md#development-setup) and
[disposable PostgreSQL suite](../../README.md#run-postgresql-integration-tests).
Verify existing Feature 010 literal commands, ordinary SMTP sends, count alerts and
classification. Query only safe metadata for the result ledger, view expiry, draft
revisions and outbound attempts. Keep message bodies and protected settings out of
saved evidence. All live outcomes are pending until observed.

## Verification record

| Check | Result |
|---|---|
| Pinned Python 3.13.18, uv lock check and locked sync | Passed. |
| Ruff lint, Ruff formatting and strict mypy | Passed. |
| Default pytest suite | 248 passed. |
| Disposable PostgreSQL 18 suite | 51 passed. |
| Live Telegram, mailbox, model and SMTP walkthrough | Pending. Automated integration tests used synthetic messages and controlled delivery boundaries. |

Automated coverage includes the restricted-role migration, automatic results,
English and Polish requests, persisted focus, stale controls, exact SMTP handoff,
authorization revocation and no repost after an uncertain Telegram acknowledgement.
Pytest reported the existing Telegram `retry_after` deprecation warnings.
