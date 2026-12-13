# Validation Quickstart: Development and QA Harness

Run this guide after implementing the [plan](plan.md). Use a clean checkout, Git, and uv 0.13.15.
Public package downloads may be needed. No application credentials or services are required.

## Run the same sequence locally and in CI

From the repository root, run each line in order and stop at the first failure.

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

Expected result ? Each command exits successfully. Pytest discovers the installation test.
The interpreter check fails for a patch other than 3.13.18. Inspect the resulting diff
to confirm checks did not change tracked files.

## Record acceptance evidence

| Criterion | Validation and expected result |
|---|---|
| [SC-001](spec.md#measurable-outcomes) | Run two fresh setups on Windows x86-64 and Ubuntu x86-64. Compare Python patch and installed distribution versions within each platform. Save the version output and verify the tracked lock remains unchanged. In separate disposable copies, remove the lock or change a dependency declaration. Locked validation must fail without regenerating the lock. |
| [SC-002](spec.md#measurable-outcomes) | Run the package test after normal locked sync. The child process uses the environment interpreter in isolated mode with an outside-checkout working directory. In a fresh disposable copy, run `uv sync --locked --no-install-project`, then the probe environment's interpreter directly (`.venv/Scripts/python.exe` on Windows or `.venv/bin/python` on Linux) with `-m pytest tests/test_packaging.py`. The test must fail because the project is absent. |
| [SC-003](spec.md#measurable-outcomes) | Match the commands and tool versions in README and CI and record a passing run for the same revision. Try five separate disposable changes: a lint violation, bad formatting, a type error, a failed test, and no discovered tests. Record a nonzero result from each intended local gate. The five hosted repetitions are accepted technical debt under [T015](tasks.md). |
| [SC-004](spec.md#measurable-outcomes) | Run from a fresh environment without product credentials or running services. Use `git check-ignore` on representative local environment and artifact paths. Confirm the example and lock remain trackable, and inspect the example for secret values. |
| [SC-005](spec.md#measurable-outcomes) | Follow the README in a clean checkout without using this guide. Find the dependency update, formatting fix, and local configuration instructions and complete the full quality sequence. |

Use disposable workspaces for negative cases. Keep intentional failures out of delivery changes
and record the passing hosted baseline before marking revised acceptance complete. Keep the
five deferred hosted failure probes listed separately from evidence obtained.
