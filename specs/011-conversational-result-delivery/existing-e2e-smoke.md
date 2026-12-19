# Minimal Feature 011 smoke test on eshopi_e2e

Use the existing `127.0.0.1:55438/eshopi_e2e` database, saved Bot and Worker
profiles, and the already authorized `shop` test mailbox. This test sends one
real reply to a test sender inbox you control. All outcomes start as **Pending**.

## 1. Migrate the existing database in place

Stop the existing E2E Bot and Worker with Ctrl+C in their terminals. In a separate
administrator PowerShell terminal, run the commands below. They use the documented
E2E administrator `eshopi_e2e_admin`. The masked prompts use its existing password.

```powershell
Set-Location C:\git\eshopi-agent
git status --short --branch
uv sync --locked
if ($LASTEXITCODE -ne 0) { throw 'Dependency sync failed.' }

$psql = 'C:/Program Files/PostgreSQL/18/bin/psql.exe'
$e2eSql = @('-X', '-W', '-h', '127.0.0.1', '-p', '55438', '-U', 'eshopi_e2e_admin', '-d', 'eshopi_e2e', '-v', 'ON_ERROR_STOP=1')
& $psql @e2eSql -c 'SELECT current_database(), current_user, version_num FROM public.alembic_version;'
if ($LASTEXITCODE -ne 0) { throw 'Could not verify the existing E2E database.' }
```

Verify `eshopi_e2e`, the administrator, and revision `0008_ai_email_reply` or
`0009_conversational_replies`. Then run the migration and reapply restricted grants.

```powershell
$adminSecret = Read-Host 'Existing eshopi_e2e_admin password' -AsSecureString
try {
    if ($adminSecret.Length -eq 0) { throw 'The administrator password is required.' }
    $encoded = [Uri]::EscapeDataString([Net.NetworkCredential]::new('', $adminSecret).Password)
    $env:ESHOPI_DATABASE_URL = "postgresql+psycopg://eshopi_e2e_admin:${encoded}@127.0.0.1:55438/eshopi_e2e"
    uv run --locked --no-env-file alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw 'E2E migration failed.' }
    uv run --locked --no-env-file alembic current
    if ($LASTEXITCODE -ne 0) { throw 'E2E revision check failed.' }
} finally {
    Remove-Item Env:ESHOPI_DATABASE_URL -ErrorAction SilentlyContinue
    Remove-Variable encoded -ErrorAction SilentlyContinue
    $adminSecret.Dispose()
    Remove-Variable adminSecret
}
& $psql @e2eSql -f .\docs\credential-store-grants.sql
if ($LASTEXITCODE -ne 0) { throw 'E2E role grants failed.' }
& $psql @e2eSql
```

Expect `0009_conversational_replies (head)`. Keep this psql session open and run:

```sql
SELECT current_database(), current_user, version_num FROM public.alembic_version;
SELECT a.alias, a.enabled, p.enabled AS smtp_enabled,
       EXISTS (
           SELECT 1 FROM public.tasks t
           JOIN public.reminder_delivery_grants m ON m.task_id = t.id
           JOIN public.email_reply_ai_grants g
             ON (g.actor_id, g.chat_id, g.bot_id) = (m.actor_id, m.chat_id, m.bot_id)
            AND g.account_id = a.id AND g.account_generation = a.authorization_generation
            AND g.mailbox = 'INBOX' AND g.revoked_at IS NULL
           WHERE t.email_account_id = a.id AND t.task_type = 'email_monitor'
             AND t.state = 'enabled' AND m.held_at IS NULL
             AND m.account_generation = a.authorization_generation
             AND m.action IN ('email_read_notify', 'email_classify_notify')
       ) AS active_reply_scope
FROM public.email_accounts a
LEFT JOIN public.email_smtp_profiles p ON p.account_id = a.id
WHERE a.alias = 'shop';
SELECT id, state, eligible_until FROM public.outbound_email_jobs
WHERE state IN ('queued', 'claimed', 'permitted') ORDER BY created_at;
```

For `shop`, expect three true flags. If the required scope is unavailable or
there are unexpected active jobs, stop and record the prerequisite as blocked.
This walkthrough uses the existing monitor, reply-AI grant and SMTP profile.

## 2. Enable Feature 011 on the existing Bot profile

Run this in the **Bot** terminal. Keep it open for the restart and cleanup. The
saved Bot and Worker profiles must already have Feature 010 enabled.

```powershell
Set-Location C:\git\eshopi-agent
$profilePath = Join-Path $env:LOCALAPPDATA 'eshopi-agent\launch\e2e\bot\settings.json'
$previousConversationalReplies = ((Get-Content -LiteralPath $profilePath -Raw |
    ConvertFrom-Json).ConversationalRepliesEnabled -eq $true)
.\scripts\setup-env.ps1 -Role Bot -Environment E2E -Configure -ConversationalRepliesEnabled $true
.\scripts\setup-env.ps1 -Role Bot -Environment E2E -ValidateOnly
.\scripts\setup-env.ps1 -Role Bot -Environment E2E -Start
```

In the **Worker** terminal, reuse the saved profile as configured.

```powershell
Set-Location C:\git\eshopi-agent
.\scripts\setup-env.ps1 -Role Worker -Environment E2E -ValidateOnly
.\scripts\setup-env.ps1 -Role Worker -Environment E2E -Start
```

## 3. Exercise one reply in Telegram

1. From an inbox you control, send a plain-text message to `shop` with a unique
   subject such as `F011 Smoke - 2026-12-19 10:30 UTC` and body
   `Could you check my order? I don't have the order number.` Use a single From
   address and leave Reply-To unset, or point it to the same controlled inbox.
2. In the psql session, save the start time before entering the first Telegram command.

   ```sql
   SELECT clock_timestamp() AS smoke_started \gset
   ```

3. In the authorized private Telegram chat, send `Show me recent email in shop`.
   Wait for the list to arrive automatically. If your synthetic message is first,
   **reply directly to that list** with `Reply to the first email`. If it is on a
   different row, use the matching **Reply to N** button. Wait for the draft result
   to arrive automatically. These steps require no UUIDs or status requests.
4. Stop only the Bot with Ctrl+C. Restart it using
   `.\scripts\setup-env.ps1 -Role Bot -Environment E2E -Start` in the same terminal.
   Send `Review this draft` as a new message. Expect the same draft and test
   recipient to appear using persisted context. Use the **Send** button on that
   reviewed draft. Inspect the exact preview and leave it unconfirmed.
5. Run the query in step 4 below. Expect two delivered `reply_operation` notices
   with confirmed message bindings and zero `reply_delivery` rows. Then **reply
   directly to the send preview** with `/confirm` within five minutes. Replay
   `/confirm` against the same preview once. Expect a safe rejection of the replay,
   an automatic SMTP acceptance notice, and one reply in the controlled inbox.
   Compare the received address, subject and body with the preview. If the send
   outcome is uncertain, record it and check the inbox before considering another send.

## 4. Verify the saved outcomes

Run this read-only query before confirmation and again after the automatic delivery
notice. Use the same psql session so `smoke_started` remains set.

```sql
SELECT n.source_kind, o.kind AS reply_operation, n.state AS notice_state,
       n.dispatch_at IS NOT NULL AS post_fenced,
       v.message_id IS NOT NULL AS message_bound,
       o.state AS operation_state, o.result_draft_revision,
       j.id AS delivery_job_id, j.state AS email_delivery_state,
       j.eligible_until - j.created_at AS delivery_window,
       (SELECT count(*) FROM public.outbound_email_attempts e
        WHERE e.job_id = j.id AND e.data_permitted_at IS NOT NULL) AS smtp_data_permits
FROM public.result_notifications n
LEFT JOIN public.conversation_views v ON v.id = n.view_id
LEFT JOIN public.email_reply_operations o
       ON n.source_kind = 'reply_operation' AND o.id = n.source_id
LEFT JOIN public.outbound_email_jobs j
       ON n.source_kind = 'reply_delivery' AND j.id = n.source_id
JOIN public.email_accounts a ON a.id = COALESCE(o.account_id, j.account_id)
WHERE n.created_at >= :'smoke_started'::timestamptz AND a.alias = 'shop'
ORDER BY n.created_at, n.id;
```

At the end, expect one `discover` row, one `draft` row, and one
`reply_delivery` row with `accepted`, a 15-minute delivery window and one DATA
permit. All three notices should be `delivered` with a post fence. The terminal
SMTP notice has no buttons and can have `message_bound = false`. Record recipient
receipt only after observing it in the controlled inbox.

## 5. Restore the Bot flag

Stop the Bot with Ctrl+C. In the same Bot terminal, restore the saved effective
flag. Leave the Worker profile, email credentials, migration and normal audit
records in place.

```powershell
.\scripts\setup-env.ps1 -Role Bot -Environment E2E -Configure -ConversationalRepliesEnabled $previousConversationalReplies
.\scripts\setup-env.ps1 -Role Bot -Environment E2E -ValidateOnly
```

Restore the Bot and Worker to their original running or stopped state. Record
**Pass**, **Fail**, or **Pending** for automatic discovery/draft/delivery notices,
context after restart, inline send preview, confirmation replay, and recipient
receipt. Save only safe metadata.
