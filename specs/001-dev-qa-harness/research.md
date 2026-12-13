# Research: Development and QA Harness

## Interpreter and dependency compatibility

**Decision** ? Pin CPython 3.13.18 and uv 0.13.15. Use the same release of `uv_build`, with
Pytest 9.2.0, Ruff 0.17.7, and Mypy 2.4.1 as the only direct development dependencies.

**Rationale** ? Python.org publishes 3.13.18, and Astral publishes managed standard CPython
builds for the targeted Windows and Linux x86-64 platforms. The selected uv, build backend,
and Ruff releases publish compatible platform wheels. Pytest publishes a universal wheel with
Python metadata that includes 3.13. Mypy publishes CPython 3.13 wheels for both platforms.
The 0.13.15 release aligns with the reported local installation and has matching build
backend artifacts. The initial lock will be generated with this release, so there is no
existing harness lock to migrate. This verifies published compatibility and artifact availability. The first lock resolution
and clean installs will verify the resulting transitive set during implementation.

- Interpreter sources ? [CPython 3.13.18](https://www.python.org/downloads/release/python-31318/),
  [Astral build artifacts](https://github.com/astral-sh/python-build-standalone/releases/expanded_assets/20261210),
  and [uv managed Python documentation](https://docs.astral.sh/uv/concepts/python-versions/).
- [uv 0.13.15 release notes](https://github.com/astral-sh/uv/releases/tag/0.13.15).
- Exact package release metadata ? [uv](https://pypi.org/project/uv/0.13.15/),
  [uv_build](https://pypi.org/project/uv-build/0.13.15/),
  [Pytest](https://pypi.org/project/pytest/9.2.0/),
  [Ruff](https://pypi.org/project/ruff/0.17.7/), and
  [Mypy](https://pypi.org/project/mypy/2.4.1/).

**Alternatives considered** ? A floating interpreter or tool release would allow drift between
workstations and CI. A second package manager or extra tooling would add maintenance. Runtime
dependencies will be evaluated with the approved features that need them.

The declared Pytest and Mypy dependency ranges show no direct overlap conflict for Python 3.13.
Pytest includes a Windows-only dependency. Compatible Windows and Linux wheels are published
for Mypy's native dependencies. Compare reproducibility within each platform.
[Pytest dependency declarations](https://github.com/pytest-dev/pytest/blob/9.2.0/pyproject.toml),
[Mypy dependency declarations](https://github.com/python/mypy/blob/v2.4.1/pyproject.toml),
[librt wheels](https://pypi.org/project/librt/0.17.0/), and
[ast-serialize wheels](https://pypi.org/project/ast-serialize/0.13.1/).

## Locking and command parity

**Decision** ? Commit a uv lock, use locked setup, and copy the same ordered commands into the
README and one Ubuntu CI job. Each check gets its own failure-propagating step.

**Rationale** ? `uv lock --check` and `--locked` enforce manifest-lock agreement. uv installs a
project with a declared build backend in editable mode by default. Keep the two command lists
short and verify parity during review. Use full commit SHAs for GitHub Actions and a fixed uv
release. Enforce the same uv version in project settings and record the reviewed action SHAs
when writing the workflow. [uv version setting](https://docs.astral.sh/uv/reference/settings/#required-version)

**Alternatives considered** ? Frozen sync skips the project/lock consistency check. Separate
shell wrappers would add cross-platform maintenance for a short sequence of portable commands.

Sources ? [uv locking and syncing](https://docs.astral.sh/uv/concepts/projects/sync/),
[uv build backend](https://docs.astral.sh/uv/concepts/build-backend/),
[uv GitHub Actions integration](https://docs.astral.sh/uv/guides/integration/github/), and
[GitHub Actions security guidance](https://docs.github.com/en/actions/reference/security/secure-use#using-third-party-actions).

## Package verification and check configuration

**Decision** ? Use a Pytest test that launches the environment's own interpreter with isolated
mode from outside the checkout. Verify both import and distribution metadata. Configure Ruff
and strict Mypy centrally.

**Rationale** ? The separate process exercises the installed package and avoids accidental imports
through the checkout or a user import path. In a fresh dependency-only environment, the negative
test must bypass automatic sync so the missing project cannot be reinstalled before verification.
Preserve Pytest's nonzero exit on empty collection. Explicit source paths give local and CI
checks the same scope.

**Alternatives considered** ? An in-tree import or a trivial passing test would give weaker
installation evidence. Runtime integration fixtures would introduce services outside this feature.

Sources ? [Python isolated mode](https://docs.python.org/3.13/using/cmdline.html#cmdoption-I),
[Pytest packaging practices](https://docs.pytest.org/en/stable/explanation/goodpractices.html),
[Pytest exit codes](https://docs.pytest.org/en/stable/reference/exit-codes.html),
[Ruff settings](https://docs.astral.sh/ruff/settings/), and
[Mypy strict mode](https://mypy.readthedocs.io/en/stable/config_file.html#strict).
