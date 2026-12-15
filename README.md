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
replies. List tasks by asking in ordinary language. To change one definition, review the bot's
preview and reply directly to it with `/confirm` within five minutes. Intervals use whole minutes
or hours. Daily and weekly schedules need a local time and an explicit zone such as
`Europe/Warsaw`. A confirmed create or resume preview explicitly authorizes scheduled
delivery to the indicated private chat. Definitions saved before scheduler support need a
confirmed resume to enable delivery. Pause and delete revoke future delivery.

If creation asks for clarification, resend the full request with the task name, reminder text,
and schedule in one message. Task mode interprets each request independently.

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
as the polling process, then run:

```powershell
uv run --locked python -m eshopi_agent.worker
```

The worker can run while polling is stopped and needs no OpenAI settings. Press **Ctrl+C**
to stop it gracefully. Stop polling and all workers before changing the authorized identity.
An unresolved Telegram send holds future delivery for that reminder. Review the outcome,
then confirm resume to authorize future slots. The worker does not resend the uncertain slot.
See the [Feature 005 smoke test](specs/005-scheduler-background-worker/quickstart.md#optional-live-smoke-test).

### Monitor an email account

Apply the current Alembic migrations. In a protected operator shell with
`ESHOPI_DATABASE_URL` configured, provision each account once. Replace the example
host with the account provider's trusted IMAP endpoint. The command prompts for the
login. It stores a reference to the worker secret.

```powershell
uv run --locked python -m eshopi_agent.worker.email_accounts provision shop --host imap.example.test --credential-ref SHOP
```

In the worker terminal only, inject the account's password or app password as
`ESHOPI_IMAP_SECRET_SHOP` through your protected environment. For a local PowerShell
test fixture, enter it at a masked prompt before starting the worker.

```powershell
$imapSecret = Read-Host 'IMAP password or app password' -AsSecureString
$env:ESHOPI_IMAP_SECRET_SHOP = [System.Net.NetworkCredential]::new('', $imapSecret).Password
Remove-Variable imapSecret
uv run --locked python -m eshopi_agent.worker
```

Use a different reference for each account. To rotate a password, update the value
behind its existing reference and restart all workers with the new setting. Use
`uv run --locked python -m eshopi_agent.worker.email_accounts disable shop` to revoke
monitoring outside Telegram. Re-enable the same account with the `enable` command
and confirm a fresh authorization in Telegram.

With task management enabled in the bot, send “Monitor shop every minute” in the
configured private chat. Check the preview and reply directly with `/confirm`. The
worker establishes an INBOX baseline and sends account aliases and counts for new
mail. It uses read-only IMAP over verified implicit TLS. OAuth-only accounts require
a future integration. The [Feature 006 smoke walkthrough](specs/006-email-integration/quickstart.md#live-walkthrough)
covers two accounts and pause and resume behavior.

### Run PostgreSQL integration tests

With the development Compose service running, create a separate test database once, then run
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
