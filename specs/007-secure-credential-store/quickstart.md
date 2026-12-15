# Feature 007 smoke test: Secure Credential Store

Status: Operator-confirmed results are recorded below. Use disposable PostgreSQL, two test IMAP inboxes, and a
test Telegram bot. Use the existing [Docker Compose setup](../../README.md#start-postgresql-and-enable-task-management).
Keep PowerShell transcripts off while entering secrets.

## 1. Prepare PostgreSQL and process credentials

Use an administrative PostgreSQL session in the application database to create the
roles below once. They must be dedicated non-owner roles without inherited privileged
memberships. Set their passwords interactively with psql and save them in protected
storage. The lock function owner has no login.

```sql
CREATE ROLE eshopi_bot LOGIN;
CREATE ROLE eshopi_worker LOGIN;
CREATE ROLE eshopi_credential_operator LOGIN;
CREATE ROLE eshopi_account_lock NOLOGIN;
```

```text
\password eshopi_bot
\password eshopi_worker
\password eshopi_credential_operator
```

Grant the login roles database connection permission if the deployment revokes the default.
Set `ESHOPI_DATABASE_URL` independently for the migration administrator, credential
operator, bot, and worker. Use a URL of the form
`postgresql+psycopg://role:encoded-password@127.0.0.1:5433/database`. Percent-encode the
password. Configure the private bot and worker with the same Telegram identity
(`TELEGRAM_BOT_TOKEN` and `TELEGRAM_AUTHORIZED_USER_ID`). For natural-language monitor
creation, set `ESHOPI_TASKS_ENABLED=true`, `ESHOPI_LLM_ENABLED=true`, `OPENAI_API_KEY`,
and `OPENAI_MODEL` in the bot. Use a Responses model that supports function calling.
Inject process variables through your vault or OS secret facility.

Generate one Fernet key for the deployment and keep a recoverable copy outside the
database backup in protected storage. For a disposable Windows smoke test, the
commands below save a DPAPI-protected test key without printing it. The saved copy
can be read by the same Windows account on the same machine. For production, use a
secret facility with tested recovery after machine loss.

```powershell
$keyDirectory = Join-Path $env:LOCALAPPDATA 'eshopi-agent'
New-Item -ItemType Directory -Force -Path $keyDirectory | Out-Null
$keyPath = Join-Path $keyDirectory 'feature-007-test-key.xml'
if (Test-Path -LiteralPath $keyPath) { throw 'Test key already exists. Reuse it for this test deployment.' }
$generatedKey = uv run --locked python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode('ascii'))"
if ($LASTEXITCODE -ne 0) { throw 'Could not generate test key.' }
ConvertTo-SecureString $generatedKey -AsPlainText -Force | Export-Clixml -LiteralPath $keyPath
Remove-Variable generatedKey
```

Load the saved key in the migration administrator shell during cutover and in the
operator and worker shells. The bot process must receive no key. For live deployments,
run the bot in an OS account or service identity that cannot access the key store.

```powershell
$keyPath = Join-Path $env:LOCALAPPDATA 'eshopi-agent/feature-007-test-key.xml'
$credentialKey = Import-Clixml -LiteralPath $keyPath
$env:ESHOPI_CREDENTIAL_KEY = [System.Net.NetworkCredential]::new('', $credentialKey).Password
Remove-Variable credentialKey
```

## 2. Migrate and provision

For a fresh database, run `uv run --locked alembic upgrade head` in the migration
administrator shell. For a Feature 006 deployment, stop polling and all workers. Take
a verified, access-restricted backup. Run `uv run --locked alembic upgrade 0004_credential_store`
before importing passwords. The application schema remains in `public` for these steps.

In the same database, run the following in the administrative **psql** session from
the repository root. This gives the bot metadata-only access and makes the account-lock
function run as its narrowly privileged owner. Configure server and SQL client logging
to omit bind parameters and protected row details.

```text
\i docs/credential-store-grants.sql
```

For an upgrade, run the importer once per legacy account in the credential operator
shell, with the key loaded and the operator database URL. Enter the exact previous
username and password at the masked prompts. Expected result is `saved` on import
and `already_imported` on repeat.

```powershell
uv run --locked python -m eshopi_agent.worker.credential_admin shop
uv run --locked python -m eshopi_agent.worker.credential_admin support
```

Run `uv run --locked alembic upgrade head` in the migration administrator shell with
the key loaded. The migration verifies imports and rejects a missing or incorrect key.
If you deliberately accept accounts awaiting imports, set
`$env:ESHOPI_ALLOW_PENDING_IMAP_IMPORTS = '1'` only for this invocation and clear it
afterward using `Remove-Item Env:ESHOPI_ALLOW_PENDING_IMAP_IMPORTS`. Pending accounts
retain their identities but cannot connect. The importer can fill them after cutover.
Remove legacy per-account password settings before restarting and keep those old
backups and configuration artifacts protected.

For fresh accounts, run the following in the operator shell. Use actual trusted
test IMAP endpoints in place of the reserved example names. Expect `saved` and two
masked prompts per account. A duplicate endpoint and exact username under another
alias returns `account_conflict`.

```powershell
uv run --locked python -m eshopi_agent.worker.email_accounts provision shop --host imap.shop.example.test
uv run --locked python -m eshopi_agent.worker.email_accounts provision support --host imap.support.example.test
```

## 3. Verify authorization, delivery and updates

Start the processes independently, including from separate Visual Studio Code
terminals. Set the role-specific URLs and launch variables first.

```powershell
# Bot terminal
uv run --locked python -m eshopi_agent.bot

# Worker terminal
uv run --locked python -m eshopi_agent.worker
```

In the authorized private Telegram chat, send `Monitor shop every minute` and reply
to the preview with `/confirm`. Repeat for `support`. Wait for both initial baselines,
then send one test message to each inbox. Expect count-only alerts for each alias.
Restart the worker and confirm test messages are detected after restart without
repeating previously delivered alerts.

An authorized database administrator can inspect safe metadata with these queries. Avoid selecting
password ciphertext and usernames for smoke-test evidence.

```sql
SELECT a.alias, a.enabled, a.authorization_generation, c.revision,
       c.account_id IS NOT NULL AS password_saved
FROM email_accounts AS a
LEFT JOIN credential_records AS c ON c.account_id = a.id AND c.integration = 'imap'
ORDER BY a.alias;

SELECT t.id, t.name, m.uidvalidity, m.scanned_through
FROM tasks AS t
JOIN mailbox_sync_state AS m ON m.task_id = t.id
WHERE t.task_type = 'email_monitor'
ORDER BY t.name;
```

Run `uv run --locked python -m eshopi_agent.worker.email_accounts replace-password shop`
from the operator shell after changing that test mailbox password. Expect only the shop
password revision to increase. Its account ID, authorization, schedule and cursor are
preserved. New messages should still arrive after the update with the worker running.

Try `SELECT login FROM email_accounts WHERE FALSE` and
`SELECT ciphertext FROM credential_records WHERE FALSE` from the bot role. Both
should be denied. The filters prevent output if the role is misconfigured.
Separately, verify with an isolated backup
restore and the original deployment key that bindings are valid. Repeat with a missing
and an unrelated test key. Expect zero successful credential reads, writes or IMAP
connections in those cases. Use an isolated test worker or the integration fixtures so
the failed attempts do not hold live monitors.

Run the full [locked QA sequence](../../README.md#development-setup) and
[PostgreSQL suite](../../README.md#run-postgresql-integration-tests). Record confirmed
results without raw database rows, mailbox details or secret values.

## Verification record

| Check | Result |
| --- | --- |
| Locked setup, Python version, Ruff lint and format, and mypy | Passed locally |
| `uv run --locked pytest` | 160 passed |
| `uv run --locked pytest -m postgres` | 33 passed against disposable PostgreSQL 18 |

### Manual smoke tests

Evidence comes from the operator's confirmed Feature 007 smoke-test report.

| Check | Result |
| --- | --- |
| Database migrations and role configuration | Passed |
| Encrypted IMAP password storage and monitoring | Passed |
| Telegram notification delivery | Passed |
| Bot permission probes for username and password ciphertext | Passed. Both queries were denied |
| Worker restart | Passed |
| Password replacement using the existing mailbox password | Passed |
| Continued monitoring after password replacement | Passed |
| Password replacement with a different provider password | Pending |
| Absence of duplicate alerts after worker restart | Pending |
| Missing or incorrect Fernet key handling in a live run | Pending |
| Isolated operational backup recovery with the original key | Pending |
| Other live cases without explicit operator confirmation, including the legacy import and cutover drill | Pending |

### Operational limitations

- The mailbox username is part of the account identity. Correcting it requires a
  new account and fresh monitor authorization.
- Fernet key rotation is deferred. Recovery depends on separately retaining the
  original Fernet key and testing its use with a restored database.
