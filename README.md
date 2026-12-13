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

## Formatting and dependency updates

Apply formatting with `uv run --locked ruff format src tests`, then rerun the quality checks.

For an intentional dependency change, edit `pyproject.toml`, run `uv lock`, review both files,
and rerun the full sequence. Use `uv lock --upgrade-package <name>` for a deliberate upgrade
within the declared constraints.

## Local configuration

The QA harness needs no environment variables and does not load an environment file.

## Run the Telegram bot

Inject `TELEGRAM_BOT_TOKEN` and `TELEGRAM_AUTHORIZED_USER_ID` through a protected local
mechanism. The ID is the numeric Telegram user ID for the one permitted account. See
`.env.example` for blank placeholders. The bot reads only the process environment.
Keep real credentials out of Git, command history, logs, prompts, and Telegram messages.

Run `uv run --locked python -m eshopi_agent.telegram_bot`. Use a private chat with the configured
account. Send `/start` or ordinary text to receive a fixed reply. Stop the foreground process
with Ctrl+C. The bot uses long polling and expects one running instance per bot credential.

The [manual smoke test](specs/002-telegram-communication/quickstart.md#manual-smoke-test)
uses a real bot in a separate, operator-authorized session. The automated tests mock Telegram.
