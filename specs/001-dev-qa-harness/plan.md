# Implementation Plan: Development and QA Harness

**Branch**: `001-dev-qa-harness` | **Date**: 2026-12-12 | **Spec**: [spec.md](./spec.md)

## Summary

Establish a locked Python environment, an installable package, and identical local and CI checks.
Use the approved architecture and keep the package free of runtime dependencies. The first test
verifies the package installation from an isolated process outside the checkout.

## Technical Context

| Area | Decision |
|---|---|
| Language and execution | CPython `3.13.18` in `.python-version`. Set `requires-python = ">=3.13,<3.14"`. Verify the exact patch in clean setups. |
| Dependencies | uv `0.13.15` for local and CI tooling. Pin `uv_build==0.13.15` in the build system. Pytest `9.2.0`, Ruff `0.17.7`, and Mypy `2.4.1` in the default `dev` group. Resolve transitive versions into `uv.lock`. |
| Storage | Git-tracked manifest, lock, and settings. Local virtual environment and caches are ignored. |
| Testing | Pytest package installation test and verification of missing-package, lock-drift, and quality-check failures. |
| Target platform | Windows x86-64 local development and Ubuntu x86-64 GitHub Actions. |
| Project type | Internal development infrastructure and a minimal installable Python package. |
| Performance goals | No throughput or latency target. Reproduce the pinned interpreter and platform-applicable dependencies in two fresh setups per platform. |
| Constraints | No runtime dependencies, credentials, application services, business logic, or application deployment changes. |
| Scope | One package and one CI job. Checks cover `src` and `tests`. Spec Kit tooling stays outside the application check scope. |

## Constitution Check

| Principles | Before research | After design |
|---|---|---|
| I?II. Simplicity and modularity | Pass | One package, one tooling configuration, and one workflow. No runtime layers or integration scaffolding. |
| III. Specification first | Pass | The approved specification governs scope and acceptance. Implementation still requires plan approval. |
| IV. Automated testing | Pass | Test the installed package and verify required failure modes. Business logic and authorization tests belong to the approved features that introduce those behaviors. |
| V?VI. Security and oversight | Pass | Credential-free checks, restricted CI permissions, and no product external actions. |
| VII?VIII. Reliability and observability | Pass | Locked setup and separately reported check failures. No application scheduling or logging changes. |
| IX?X. Documentation and review | Pass | Update the README with verified commands, record acceptance evidence, and retain human review before merge. |

No constitution violations were identified. Any violation discovered during implementation must be
resolved before merging.

## Project Structure

### Documentation (this feature)

```text
specs/001-dev-qa-harness/
??? spec.md
??? plan.md
??? research.md
??? data-model.md
??? quickstart.md
```

### Source Code (repository root)

Proposed implementation files

```text
.python-version
pyproject.toml
uv.lock
.gitignore
.env.example
README.md
.github/workflows/quality.yml
src/eshopi_agent/__init__.py
tests/test_packaging.py
```

**Structure Decision** ? Use the `src` layout and centralize configuration in `pyproject.toml`.
The distribution is named `eshopi-agent` and the import package is `eshopi_agent`. There is
no product API or command-line interface in this scope.

## Implementation Sequence

1. Declare the Python patch and enforce the uv pin via `[tool.uv]` with
   `required-version = "==0.13.15"`. Set up the minimal package with `uv_build` and add
   only the three development tools. Generate and review `uv.lock`. Use locked sync for routine
   setup and reserve lock updates for deliberate dependency changes.
2. Configure Pytest discovery under `tests`, strict config and marker checking, and importlib
   mode. Test the package in an isolated child interpreter from a temporary working directory.
   Compare the installed distribution metadata and import behavior.
3. Configure Ruff for `py313` with rules `E4`, `E7`, `E9`, `F`, `I`, `B`, and `UP`.
   Use formatter check mode for the quality gate. Configure Mypy with `python_version = "3.13"`
   and `strict = true`. Keep missing-import errors enabled.
4. Add one Ubuntu quality job for pull requests and pushes to `main`. Pin checkout and setup-uv
   actions to reviewed full commit SHAs, set `contents: read`, and disable checkout credential
   persistence. Install uv 0.13.15 and run the exact README sequence as separate steps
   without failure suppression. The sequence verifies the interpreter after locked sync.
5. Add ignore rules for local environment files, virtual environments, caches, coverage, and build
   output. Keep `.env.example` trackable, with guidance and no secret values or required settings.
   Document setup, routine checks, formatting fixes, deliberate lock updates, and safe local
   configuration in the README.
6. Run the [validation guide](quickstart.md) on Windows and Ubuntu and attach evidence for
   SC-001 through SC-005. Require a passing hosted baseline and verify each controlled failure
   locally. Track hosted repetitions of the five failure probes as accepted technical debt
   under T015.

## Requirement Traceability

| Requirements | Acceptance evidence |
|---|---|
| FR-001 and FR-002 | SC-001 checks the interpreter, repeatable installs, and missing or stale locks. |
| FR-003 and FR-006 | SC-002 verifies the installed package and its absence. SC-003 covers failing and empty test runs. |
| FR-004, FR-005, and FR-007 | SC-003 verifies local failure behavior and a matching passing hosted baseline. Review CI triggers for both pull requests and pushes to the default branch. The five hosted failure probes are deferred. |
| FR-008 and FR-009 | SC-004 verifies credential-free operation and ignore rules. |
| FR-010 | SC-005 verifies that the README alone is sufficient for setup and checks. |

## Complexity Tracking

No violations or corrective actions at planning time.
