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

No environment variables are required for the harness. The tracked `.env.example` contains only
comments. Keep future local configuration in an ignored `.env` file and keep real credentials
out of source control, logs, prompts, and Telegram. The quality checks do not load a local
environment file.
