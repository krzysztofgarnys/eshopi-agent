# eshopi-agent

An AI-powered virtual employee for recurring work. See the [product vision](docs/product-vision.md)
and [architecture](docs/architecture.md) for the planned application.

## Development setup

Install Git and [uv 0.13.15](https://github.com/astral-sh/uv/releases/tag/0.13.15). Check the
version with `uv --version`. uv installs the pinned CPython 3.13.18, so a separate Python
installation is unnecessary. Bootstrap may download Python and packages. No application services
or credentials are required.

From a clean checkout, run these commands from the repository root in order. Stop at the first
failure. GitHub Actions runs the same sequence on pull requests and pushes to `main`.

```text
uv python install
uv lock --check
uv sync --locked
uv run --locked python -c "import sys; raise SystemExit(sys.version_info[:3] != (3, 13, 18))"
uv run --locked ruff check src tests
uv run --locked ruff format --check src tests
uv run --locked mypy src tests
uv run --locked pytest
```

The locked setup fails if `uv.lock` is missing or stale. Pytest verifies that the installed
package imports in an isolated Python process outside the checkout.

## Codex feature workflow

Open a Codex session in this repository. The repo-local skills reuse Spec Kit and the QA
commands in this guide.

| Skill | Example prompt |
|---|---|
| [Prepare](.agents/skills/prepare-feature/SKILL.md) | `$prepare-feature Prepare the supplied requirements for review.` |
| [Implement](.agents/skills/implement-feature/SKILL.md) | `$implement-feature Implement the approved feature on this branch and leave the changes local.` |
| [Finalize](.agents/skills/finalize-feature/SKILL.md) | `$finalize-feature Record the confirmed smoke-test results and verify readiness for review.` |

Resume preparation after each Spec Kit review gate is approved. Once the specification, plan,
and tasks are ready, approve implementation explicitly. Authorize any commit, push, or pull
request you want Codex to perform.

## Formatting and dependency updates

Apply formatting with `uv run --locked ruff format src tests`, then rerun the quality checks.

For an intentional dependency change, edit `pyproject.toml`, run `uv lock`, review both files,
and rerun the full sequence. Use `uv lock --upgrade-package <name>` for a deliberate upgrade
within the declared constraints.

## Local configuration

The default QA checks need no environment variables and do not load an environment file.
The separately selected PostgreSQL integration tests require a test database URL.

## Run the Telegram bot

Inject `TELEGRAM_BOT_TOKEN` and `TELEGRAM_AUTHORIZED_USER_ID` through a protected local
mechanism. The ID is the numeric Telegram user ID for the one permitted account. See
`.env.example` for blank placeholders. The bot reads only the process environment.
Keep real credentials out of Git, command history, logs, prompts, and Telegram messages.

Run `uv run --locked python -m eshopi_agent.bot`. Use a private chat with the configured
account. Send `/start` or ordinary text to receive a fixed reply. Stop the foreground process
with Ctrl+C. The bot uses long polling and expects one running instance per bot credential.
The [Telegram smoke test](specs/002-telegram-communication/quickstart.md#manual-smoke-test)
uses a real bot in a separate, operator-authorized session.

### Inspect skills and capability gaps

In PostgreSQL-backed task mode, send `/skills` in the authorized private chat
to list implemented capabilities, known configuration blockers and applicable
approval requirements. Send `/gaps` to see capability gaps and counts for the
current actor, chat and bot. Both commands are read-only and make no LLM calls.
Apply the latest migration before using gap capture and reporting.

The existing tool selector interprets English and Polish requests using the complete skill catalog.
When the Bot proposes a gap, check the displayed category and reply directly with `/confirm`
within five minutes if it matches your request. Confirmed known gaps count immediately.
Confirmed new categories enter scoped human review. Recording demand grants no authority to run work.
The deployment owner can list, approve, reject or merge proposals using `python -m eshopi_agent.review_capabilities`.
Approval publishes reviewed occurrence counts. Each Telegram delivery counts once. Unsafe or inconclusive
interpretations, disabled workflows and execution errors do not create gaps. See the [Feature 016 verification guide](specs/016-skills-registry-capability-gaps/quickstart.md).

### Enable OpenAI replies

OpenAI generation defaults to off. Before enabling it, review the
[OpenAI API data controls](https://developers.openai.com/api/docs/guides/your-data) for your
project. The bot sends the system instruction, the current message, and up to six delivered
user/assistant pairs. It requests `store=false` for response retrieval. OpenAI may still retain
content under applicable data controls, including for abuse monitoring.

To opt in, set `ESHOPI_LLM_ENABLED=true` through the protected launch environment. Supply
`OPENAI_API_KEY` and choose a Responses API model available to your project in `OPENAI_MODEL`.
Optionally set `ESHOPI_SYSTEM_PROMPT` to replace the built-in instruction. Restart the bot
after changing settings. Keep secrets out of the system instruction and chat messages.

The instruction, each input message, and each reply are limited to 2,000 characters. Context
is kept in memory and clears on restart. A generation failure returns a fixed fallback,
and `/start` always returns `eshopi-agent is ready.` to the authorized user.

The [manual LLM smoke test](specs/003-llm-integration/quickstart.md#manual-llm-smoke-test)
requires separate operator authorization. Automated tests mock Telegram and OpenAI.

### Start PostgreSQL and enable task management

Install Docker Desktop with the Compose plugin and start Docker Desktop. In a PowerShell
terminal at the repository root, run these commands. Enter a development database password
at the masked prompt.

```powershell
$env:POSTGRES_DB = 'eshopi_agent'
$env:POSTGRES_USER = 'eshopi_dev'
$credential = Get-Credential -UserName $env:POSTGRES_USER -Message 'Enter a local PostgreSQL password'
$env:POSTGRES_PASSWORD = $credential.GetNetworkCredential().Password
$encodedPassword = [Uri]::EscapeDataString($env:POSTGRES_PASSWORD)
$env:ESHOPI_DATABASE_URL = "postgresql+psycopg://${env:POSTGRES_USER}:${encodedPassword}@127.0.0.1:5433/${env:POSTGRES_DB}"
docker compose --env-file .env.example up -d --wait db
uv run --locked alembic upgrade head
```

Compose publishes PostgreSQL at `127.0.0.1:5433`. PostgreSQL listens on port `5432` inside
the container. Both host connection URLs use port `5433`, including the application URL
in the VS Code environment file. Use the same database settings on subsequent starts.
`docker compose --env-file .env.example stop db` stops the service and keeps its named volume.
Run it from a shell with the same Compose settings.

Supply `ESHOPI_TASKS_ENABLED=true`, `ESHOPI_LLM_ENABLED=true`, `ESHOPI_DATABASE_URL`,
`OPENAI_API_KEY`, `OPENAI_MODEL`, `TELEGRAM_BOT_TOKEN`, and `TELEGRAM_AUTHORIZED_USER_ID`
through protected operator settings. Select a Responses model that supports function calling.
Task mode sends the current ordinary request with task schemas and uses application-authored
replies. Send `List tasks` to see all your reminders and email monitors, including paused and
held tasks. Long lists arrive in multiple messages automatically. If a pause, resume,
or delete request matches several tasks, send the number of the intended task as your
next task message within five minutes. You can also use its displayed UUID. To change
one definition, review the bot's
preview and reply directly to it with `/confirm` within five minutes. Intervals use whole minutes
or hours. Daily and weekly schedules need a local time and an explicit zone such as
`Europe/Warsaw`. A confirmed create or resume preview explicitly authorizes scheduled
delivery to the indicated private chat. Definitions saved before scheduler support need a
confirmed resume to enable delivery. Pause and delete revoke future delivery.

If creation asks for clarification, resend the full request with the task name, reminder text,
and schedule in one message. The short-lived numbered selection is available only in the
same private chat and clears on restart. Selecting a number opens the confirmation
preview for the original operation and exact task. Reply to that preview with `/confirm`.

### Run Feature 004 in Visual Studio Code

1. Open the repository folder in VS Code. Install the Microsoft Python and Python Debugger
   extensions, then run `uv sync --locked` from the repository root.
2. Run **Python: Select Interpreter** and choose `.venv/Scripts/python.exe` on Windows
   (`.venv/bin/python` on Linux or macOS).
3. Start PostgreSQL and apply migrations using the commands above. Keep the bot settings in
   your protected local environment. The existing **Eshopi Agent - Telegram** launch profile
   can load them from the workspace's Git-ignored `.env` file. Add the task settings listed
   above locally and keep the file out of Git.
4. Open **Run and Debug**, select **Eshopi Agent - Telegram**, and press **F5**. Send
   `/start` from the configured Telegram private chat. Stop debugging before starting another
   bot instance with the same token.

### Run the scheduled worker

Apply the current Alembic migrations using the Docker setup above. In a separate terminal,
inject `ESHOPI_DATABASE_URL`, `TELEGRAM_BOT_TOKEN`, and `TELEGRAM_AUTHORIZED_USER_ID`
through the protected process environment. Use the same database and Telegram identity
as the polling process, with a separate worker database role for IMAP deployments.
Inject the external Fernet key into the worker only when monitoring email. Then run:

```powershell
uv run --locked python -m eshopi_agent.worker
```

The worker can run while polling is stopped and needs no OpenAI settings. Press **Ctrl+C**
to stop it gracefully. Stop polling and all workers before changing the authorized identity.
An unresolved Telegram send holds future delivery for that reminder. Review the outcome,
then confirm resume to authorize future slots. The worker does not resend the uncertain slot.
See the [Feature 005 smoke test](specs/005-scheduler-background-worker/quickstart.md#optional-live-smoke-test).

### Run a workflow

With migration `0016_workflow_engine` applied, use the protected owner profile to
import a reviewed YAML definition. Start the task-enabled Bot and Worker with
their separate database roles. In the authorized private chat, use `/workflows`,
`/workflow_run <workflow-id>@<revision>`, and `/workflow_status <run-id>`.
Use `/workflow_schedule <workflow-id>@<revision> <schedule>` for recurring runs
and `/workflow_pause <workflow-id>` to revoke future dispatch. Reply directly
with `/confirm` to a signed change preview. Follow the
[Feature 017 operator walkthrough](specs/017-workflow-engine-foundation/quickstart.md#manual-telegram-walkthrough).

### List registered email accounts

Ask `List email accounts` or `Pokaż konta e-mail` in the authorized private Telegram chat.
The reply includes aliases, IMAP hosts and ports, account status, and any of your monitors
with their schedules, AI mode, and delivery status. Disabled and unmonitored accounts
are included. A stale grant shows **Reauthorization required**. The list needs no
confirmation and uses multiple messages when needed.

For an existing deployment, have the database administrator reapply
[`docs/credential-store-grants.sql`](docs/credential-store-grants.sql) before using the
tool. The bot role gains column-level read access to host and port. Its access to
usernames, credential ciphertext, and the key verifier remains denied.

### Monitor an email account

Follow the [credential store quickstart](specs/007-secure-credential-store/quickstart.md)
to set up role isolation, migrate existing accounts, and inject the deployment Fernet key
into the operator and worker processes from protected external storage. Use a distinct
bot database role that cannot read usernames, encrypted passwords or the key verifier.

In the credential operator shell, with `ESHOPI_DATABASE_URL` and `ESHOPI_CREDENTIAL_KEY`
in the protected process environment, provision an account at its trusted IMAP endpoint.

```powershell
uv run --locked python -m eshopi_agent.worker.email_accounts provision shop --host imap.example.test
```

The command prompts for the exact username and password. PostgreSQL retains the protected
username and stores only an encrypted password. Password replacement requires the same
account identity. It takes effect on the next authorized read without restarting the worker.

```powershell
uv run --locked python -m eshopi_agent.worker.email_accounts replace-password shop
uv run --locked python -m eshopi_agent.worker.email_accounts disable shop
```

Use `enable` to restore availability after a disable, then confirm a fresh authorization
in Telegram. For a held monitor, confirm resume after fixing its credentials.

With task management enabled in the bot, send "Monitor shop every minute" in the
configured private chat. Check the preview and reply directly with `/confirm`. The worker
establishes an INBOX baseline and sends account aliases and counts for new mail. It uses
read-only IMAP over verified implicit TLS. OAuth-only accounts require a future integration.

### Classify email with AI

Follow the [classification quickstart](specs/008-ai-email-classification/quickstart.md)
to upgrade PostgreSQL and apply the worker-only grants. Review provider data controls
before enabling the feature. Set `ESHOPI_EMAIL_CLASSIFICATION_ENABLED=true` in the
bot and worker, and give the Worker its own protected `OPENAI_API_KEY` and `OPENAI_MODEL`.

In the authorized private chat, send `Enable AI classification for shop` for an
existing monitor. Review the content scope and alert details, then reply to the
preview with `/confirm`. Use `Disable AI classification for shop` and confirm to
return to count-only alerts. Important and Requires response can include validated
AI summaries. The application stores no raw email content and expires summary text
after 30 days. The provider, database backups and Telegram history have their own
retention.

### Recover from temporary email failures

Authorized inbox monitors and AI classification retry eligible transient failures automatically.
Retry timing survives a Worker restart. The nominal delay starts at 30 seconds and doubles
with jitter to a 15-minute cap. A longer verified provider minimum takes precedence.
The Bot sends one notice after three consecutive transient failures and one recovery notice
if the outage notice was delivered. Counts can continue during classification recovery.

Review `List my tasks` for holds and classifier configuration issues, correct the cause,
then use the existing confirmed task or classification controls to restore authorization.
Paused, revoked and previously held monitors require operator action. Uncertain external
deliveries and SMTP retain their existing handling.
[Feature 012 verification guide](specs/012-automatic-error-recovery/quickstart.md)

### Set up and launch a role on Windows

Apply the migrations and role grants as an administrator before enabling database-backed
roles. To configure Bot, Worker, and Credential Operator together, run this from the
repository root:

```powershell
.\scripts\setup-env.ps1 -Environment Local -Configure
```

Use `-Environment E2E` for the isolated E2E database. This command fills missing
settings and keeps saved values. It asks for the shared Telegram identity and local
database endpoint once, and reuses the saved deployment Fernet key. If neither role
has a key, supply the existing key at the masked prompt or use `-FernetKeyPath` with
a protected CLIXML file. Setup does not generate a key. Database passwords and OpenAI
keys stay in separate protected files for each role. If saved profiles disagree on a
shared value, setup asks you to resolve the mismatch using role-specific configuration.

Use a role-specific command to configure just one role or update existing settings:

```powershell
.\scripts\setup-env.ps1 -Role Bot -Environment Local -Configure
.\scripts\setup-env.ps1 -Role Worker -Environment Local -Configure
.\scripts\setup-env.ps1 -Role CredentialOperator -Environment Local -Configure
```

Use the same Telegram identity for Bot and Worker. Supply each role's PostgreSQL password
at its masked prompt. The Worker and Credential Operator use the same deployment Fernet
key. Setup can import it from an existing protected CLIXML file with `-FernetKeyPath`.
Local profiles reuse the protected Bot and Worker files under
`%LOCALAPPDATA%\eshopi-agent\launch`. E2E profiles use its `e2e` subdirectory
and target `127.0.0.1:55438/eshopi_e2e`. Setup reuses existing protected files
and prompts only for newly required secrets. For OS-level isolation, configure each role
under its own Windows account. [PowerShell CLIXML documentation](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.utility/export-clixml#example-3-encrypt-an-exported-credential-object)

For a scripted update, supply `-Settings` or any of the named settings or secret
parameters with `-Configure`. These calls run without prompts and preserve omitted
settings and protected files. `-OpenAIModel` sets `Model`, `-TelegramUserId`
sets `AuthorizedUserId`, and `-EmailClassificationEnabled` sets `ClassificationEnabled`.
`-LlmEnabled` sets the Bot's `LlmEnabled` setting. If the hashtable supplies the same setting, the named
parameter takes precedence. The existing `-Configure` command without those
parameters still prompts interactively.

```powershell
.\scripts\setup-env.ps1 -Role Worker -Environment Local -Configure -Settings @{ Model = 'your-responses-model' }
.\scripts\setup-env.ps1 -Role Worker -Environment Local -Configure -OpenAIModel 'your-responses-model' -TelegramUserId 123456789

$workerKey = Read-Host 'New Worker OpenAI API key' -AsSecureString
try {
    .\scripts\setup-env.ps1 -Role Worker -Environment Local -Configure -OpenAIApiKey $workerKey
} finally {
    $workerKey.Dispose()
}
```

For an existing Bot profile with OpenAI turned off, supply `-LlmEnabled $true`,
`-OpenAIModel`, and `-OpenAIApiKey` in the same command. For the Worker, use
`-EmailClassificationEnabled $true` with its model and key. Bot classification
controls also require task management. Use `-Settings @{ TasksEnabled = $true }`
and supply the Bot database password if the profile has no saved database URL.
Pass `$false` explicitly to disable a feature while preserving its encrypted key.

| Settings keys | Allowed roles |
| --- | --- |
| `AuthorizedUserId`, `ClassificationEnabled`, `Model` | Bot, Worker |
| `LlmEnabled`, `TasksEnabled` | Bot |
| `DatabaseHost`, `DatabasePort`, `DatabaseName` | Database-backed profiles. Supply `-DatabasePassword` with endpoint changes. E2E uses the fixed endpoint above. |

The feature switches take PowerShell booleans. On a new scripted profile, they default
to `$false`. Pass secrets as `SecureString` values with `-TelegramBotToken` (Bot or
Worker), `-DatabasePassword` (database-backed roles), `-FernetKey` (Worker or Credential
Operator), or `-OpenAIApiKey` (Bot or Worker when its OpenAI feature is enabled).
An explicitly supplied secret replaces only that role's protected value. Supply the
existing deployment Fernet key when updating its local copy. The script does not
re-encrypt credentials stored in PostgreSQL. Use `-ValidateOnly` after an update to
check the saved profile and database access.

Start Bot and Worker in separate Windows PowerShell terminals:

```powershell
.\scripts\setup-env.ps1 -Role Bot -Environment Local -Start
.\scripts\setup-env.ps1 -Role Worker -Environment Local -Start
```

Use `-ValidateOnly` to preflight without starting a process. Omit the action switch
to load a validated role into the current terminal. For example, load
`CredentialOperator` and invoke the provisioning commands below with
`uv run --locked --no-env-file`. Each switch clears prior application settings,
and a failed preflight leaves them cleared. `-Start` and `-ValidateOnly`
also clear settings when finished. Keep the migration administrator and QA database
settings in separate terminals.

Bot and Worker can use different OpenAI keys and models. Both profiles expose their own
`OPENAI_API_KEY` and `OPENAI_MODEL` when required. An existing worker classification
key file remains usable. Use `-DisableClassification` on both launch commands for a
deployment-wide pause, or turn the option off in both profiles. This leaves saved
per-monitor grants intact. While Worker classification is off, classified monitors can
enter a hold. Use the confirmed count-only operation for a monitor that needs to keep
running. Enabling the deployment option still requires separate confirmation per monitor.

Preflight reports missing variable names and safe database role, schema, permission, and
key diagnostics. It does not contact Telegram or OpenAI.

### Send a one-time email from Telegram

Apply Alembic migration `0007_smtp_email_sending` and reapply
[the credential-store role grants](docs/credential-store-grants.sql). In the protected
Credential Operator shell, configure and verify a sender on an existing account. The
example uses reserved host and address names. Substitute your approved submission endpoint
and From address.

```powershell
uv run --locked --no-env-file python -m eshopi_agent.worker.email_accounts configure-smtp shop --host smtp.example.test --port 465 --tls implicit-tls --from-address shop@example.test --credential-mode shared
uv run --locked --no-env-file python -m eshopi_agent.worker.email_accounts verify-smtp shop
```

For STARTTLS, select `--tls starttls` and the provider's submission port. Shared configuration
uses the existing IMAP login and password. Separate configuration obtains the SMTP login and
password through masked prompts. Verification authenticates without submitting a message.
Use `replace-shared-password shop` for shared credentials. That command checks both endpoints
and commits both bindings together. The existing `replace-password shop` directs shared
accounts to that command. For separate credentials use `replace-password shop` for IMAP and
`replace-smtp-password shop` for SMTP. Use `disable-smtp shop` to revoke SMTP sending for an
account while continuing IMAP monitoring.

In the authorized private Telegram chat, send the complete message in this form:

```text
Send an email from shop to buyer@example.test with subject "Shipment update".
Body:
Your parcel will leave tomorrow.
```

Use a comma-separated list for up to five recipients. Review the full preview and reply
directly with `/confirm` within five minutes. The bot returns the job reference after
durable queueing. Send `Check email delivery status for <job UUID>` to read its saved
outcome from the same chat. Accepted means the SMTP server acknowledged submission.
An uncertain result requires operator review and the worker does not resubmit it.
See the [disposable smoke walkthrough](specs/009-smtp-email-sending/quickstart.md).

### Draft a reply to received email

Apply the latest migration and [restricted database grants](docs/credential-store-grants.sql)
before launching the updated Bot and Worker. With both protected profiles already configured,
enable reply drafting for each role:

```powershell
.\scripts\setup-env.ps1 -Role Bot -Environment Local -Configure -EmailReplyEnabled $true
.\scripts\setup-env.ps1 -Role Worker -Environment Local -Configure -EmailReplyEnabled $true
```

The Bot uses task management and the Worker uses its protected OpenAI model and key.
You can provide the Worker's `-OpenAIModel` and secure `-OpenAIApiKey` in the same
configuration command. The global setting defaults to off and is independent of
classification. An active INBOX monitor provides mailbox access. In the authorized
private chat, request `Enable AI reply drafting for shop` and confirm the mailbox
policy once.

Use `List recent email in shop` and `Show recent email <lookup-id>` to obtain a
message reference. `Draft a reply to <message-ref>` starts generation immediately
under the active mailbox grant. Use `Show reply request <request-id>` and
`Show reply draft <draft-id>` to review the result. Add `Language: en` or
`Language: pl` on a new line to choose the reply language. Use `Edit reply draft
<draft-id>` with a separate `Body:` block, `Regenerate reply draft <draft-id>`,
or `Discard reply draft <draft-id>` to manage the draft.

`Send reply draft <draft-id>` displays the complete preview. Reply directly with
`/confirm` within five minutes to queue that revision. The queued job then has
its own 15-minute delivery deadline. Use the existing email delivery status command.
`Disable AI reply drafting for shop` revokes the grant through the same permission
controls. Revocation blocks outstanding reply work before SMTP submission.
See the [Feature 010 walkthrough](specs/010-ai-email-reply-generation/quickstart.md).

### Use conversational email replies

After applying the latest migration and database grants, enable the optional Bot
setting in an existing profile with Feature 010 enabled.

```powershell
.\scripts\setup-env.ps1 -Role Bot -Environment Local -Configure -ConversationalRepliesEnabled $true
.\scripts\setup-env.ps1 -Role Bot -Environment Local -ValidateOnly
```

In the authorized private chat, use **Helpful** or **Not helpful** on an eligible
draft result. A negative rating can include a reason or a short comment. Reply
directly to the feedback prompt with up to 400 characters and omit email text and
credentials. The first accepted rating belongs to that draft revision. Its
optional comment is cleared when the revision's draft content is replaced or
removed.

The existing classification and AI reply-generation records retain measured
model-call duration and the reported model when available. Accepted AI revisions,
completed discards, and confirmed sends are distinguishable through their
existing records. Sending still requires confirmation. See the
[Feature 013 verification guide](specs/013-execution-evaluation-feedback/quickstart.md).

In the authorized private chat, try `Show me recent email in shop` or
`Pokaż ostatnie e-maile z konta shop`. The chat receives the result automatically.
Reply to the list with `Reply to the first email` or `Odpisz na pierwszy e-mail`,
or select its button. Draft results include review, revise, discard and send controls.
**Send** opens the exact review preview and still requires a direct `/confirm`.
Recent reply context is saved for 24 hours of inactivity. Existing Feature 010
commands are also available. [Feature 011 smoke tests](specs/011-conversational-result-delivery/quickstart.md)

### Evaluate and activate email prompts

Apply the current migrations and [restricted database grants](docs/credential-store-grants.sql)
before starting the updated Worker. The current classification and reply prompts
become the active baselines. Feature 013 execution records identify the prompt
version selected for new model work, including classification retries.

Use the protected database-owner context and the
[Feature 014 quickstart](specs/014-prompt-versioning-ai-evals/quickstart.md) to
register a reviewed candidate, evaluate it on packaged synthetic cases, compare
it with the active version, and explicitly activate or restore a prompt. Reply
evaluation takes a separate judge model and reuses the Worker provider key in
the operator process. Dataset and judge prompt revisions identify their exact
content by SHA-256.

Use permitted production feedback metadata to select regression themes. Review
the synthetic expectations independently and keep production mail, drafts,
and comments out of the datasets.

Use `prompt_ops improve` to propose one inactive candidate and compare it with
the current prompt on the same reviewed dataset. The protected command requires
explicit provider opt-in. Reply improvement can use retained structured ratings
when the original grants and exact prompt attribution still hold. Review the
result before deciding whether to run Feature 014's separate activation
command. [Feature 015 verification](specs/015-prompt-improvement-agent/quickstart.md)

### Run PostgreSQL integration tests

With the development Compose service running, use a fresh, separate test database, then run
the marked tests. The test suite applies Alembic migrations itself.

```powershell
docker compose --env-file .env.example exec -T db createdb -U $env:POSTGRES_USER eshopi_agent_test
$env:ESHOPI_TEST_DATABASE_URL = "postgresql+psycopg://${env:POSTGRES_USER}:${encodedPassword}@127.0.0.1:5433/eshopi_agent_test"
uv run --locked pytest -m postgres
```

Keep the test URL separate from the application URL. The test database name must end in
`_test`. The unmarked QA command remains usable without PostgreSQL. GitHub Actions starts a
disposable PostgreSQL service and requires the marked suite in addition to the existing gates.

See the [Feature 004 smoke walkthrough](specs/004-tool-calling-task-management/quickstart.md#manual-operator-smoke-test).
