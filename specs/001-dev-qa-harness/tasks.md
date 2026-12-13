# Tasks: Development and QA Harness

**Input** ? [spec.md](spec.md), [plan.md](plan.md), [research.md](research.md),
[data-model.md](data-model.md), and [quickstart.md](quickstart.md).

**Prerequisites** ? Use the approved specification and plan. Keep the scope to the installable
package and development tooling. Runtime dependencies, product services, business logic, and
deployment changes are outside this feature.

**Tests** ? The package installation test and controlled failure checks are required.
Checkboxes reflect the implementation evidence below.

## Format

Each task has a sequential ID, an optional [P] marker for parallel work, and a story label
within story phases. Dependencies are listed by ID. Paths in task descriptions are relative
to the repository root unless they link to a design document.

## Phase 1: Setup (Shared Infrastructure)

- [X] T001 [P] Set the exact project interpreter to CPython 3.13.18 in `.python-version`, matching the interpreter row in [data-model.md](data-model.md) (FR-001).
- [X] T002 [P] Define `eshopi-agent` in `pyproject.toml` with `requires-python = ">=3.13,<3.14"`, an empty runtime dependency list, `uv_build==0.13.15` as the build backend requirement, `tool.uv.required-version = "==0.13.15"`, and exact dev pins for Pytest 9.2.0, Ruff 0.17.7, and Mypy 2.4.1. Follow the project metadata row in [data-model.md](data-model.md) (FR-001, FR-002, FR-008).

## Phase 2: Foundational (Blocking Prerequisites)

- [X] T003 Configure Pytest in `pyproject.toml` to discover `tests` with strict config, strict markers, and importlib mode. Preserve the nonzero exit on empty collection (depends on T002, FR-006).
- [X] T004 Verify the bootstrap uses uv 0.13.15 and that `uv python install` resolves the interpreter declared in `.python-version`. Record the observed versions or the platform blocker (depends on T001?T003, FR-001).

## Phase 3: User Story 1 - Set up a reproducible environment (P1)

**Independent test** ? Repeat locked setup in two clean environments per target platform.
Verify package import from outside the checkout and rejection of missing or stale locks.

### Tests for User Story 1

- [X] T005 [US1] Write `tests/test_packaging.py` to invoke `sys.executable` with isolated mode from a temporary directory outside the checkout. Verify import of `eshopi_agent` and installed metadata for `eshopi-agent`, with no custom import path or credentials (depends on T004, FR-003, FR-006).

### Implementation and verification for User Story 1

- [X] T006 [US1] Create the minimal package at `src/eshopi_agent/__init__.py` with no application behavior or import-time service access (depends on T005, FR-003).
- [X] T007 [US1] Generate `uv.lock` with uv 0.13.15 from `pyproject.toml`. Verify direct pins and platform-applicable transitives against the lock row in [data-model.md](data-model.md) (depends on T006, FR-002).
- [X] T008 [US1] Run `tests/test_packaging.py` after locked sync. In a separate fresh environment populated by `uv sync --locked --no-install-project`, run the same test using that environment's Python directly so syncing cannot reinstall the package. Record both expected outcomes (depends on T007, FR-003, FR-006, SC-002).
- [X] T009 [P] [US1] Perform two fresh locked setups per platform on Windows x86-64 and Ubuntu x86-64 using `.python-version`, `pyproject.toml`, and `uv.lock`. Compare exact Python and applicable installed versions within each platform. Verify the manifest and lock remain unchanged (depends on T007, FR-001, FR-002, SC-001).
- [X] T010 [P] [US1] In separate disposable copies, remove `uv.lock` or change a dependency declaration in `pyproject.toml`. Exercise lock validation and locked setup. Record nonzero results and verify the missing lock stays absent and the stale lock stays unchanged (depends on T007, FR-002, SC-001).

## Phase 4: User Story 2 - Get matching quality results locally and in CI (P1)

**Independent test** ? Compare local and hosted results for the same clean revision, then verify
that each required local check rejects its controlled failure independently.

### Implementation for User Story 2

- [X] T011 [US2] Configure Ruff in `pyproject.toml` for `py313` and rules `E4`, `E7`, `E9`, `F`, `I`, `B`, and `UP`. Configure Mypy for Python 3.13 with strict mode and no global missing-import suppression. Scope both tools to `src` and `tests`, with separate read-only lint and format checks (depends on T007, FR-004, FR-005).
- [X] T012 [P] [US2] Create `.github/workflows/quality.yml` with one Ubuntu x86-64 job for pull requests and pushes to `main`. Review and pin checkout and setup-uv by full commit SHA, disable checkout credential persistence, grant `contents: read`, install uv 0.13.15, and run every command from [quickstart.md](quickstart.md#run-the-same-sequence-locally-and-in-ci) as a separate step without failure suppression (depends on T011, FR-001, FR-004?FR-008).
- [X] T013 [P] [US2] Update `README.md` with bootstrap prerequisites, the exact [quickstart command sequence](quickstart.md#run-the-same-sequence-locally-and-in-ci), formatting fixes, deliberate lock updates, and safe local configuration. Document that the harness needs no product credentials or running services (depends on T011, FR-007, FR-008, FR-010).

### Tests for User Story 2

- [X] T014 [US2] Compare the ordered commands, targets, versions, interpreter check, and failure handling in `README.md` and `.github/workflows/quality.yml`. Run the full sequence locally and record a passing hosted job for the same revision when an authorized run is available. Label the clean hosted evidence so it can also support SC-004 under the reuse conditions below (depends on T008, T012, T013, FR-004?FR-007, SC-003).
- [ ] T015 [US2] Deferred as accepted technical debt. The five isolated probes in `src/eshopi_agent/__init__.py` or `tests/test_packaging.py` already reached their intended local gates. Follow-up work is to repeat each probe in an explicitly authorized disposable test pull request or equivalent hosted validation path. Record each probe revision, CI run link, and intended failed step in `.github/workflows/quality.yml`. Keep probe changes out of the delivery branch and `main` (depends on T014, FR-004?FR-007, SC-003 local portion verified).

## Phase 5: User Story 3 - Work without live credentials (P2)

**Independent test** ? Use a clean credential-free environment and confirm the expected ignored
and trackable files. This work can start after foundational setup.

### Implementation for User Story 3

- [X] T016 [P] [US3] Add root `.gitignore` rules for local environment files, virtual environments, caches, coverage, and build artifacts. Allow `.env.example` and `uv.lock` to remain trackable, per the ignore-policy row in [data-model.md](data-model.md) (depends on T004, FR-009).
- [X] T017 [P] [US3] Add a comments-only `.env.example` explaining that the harness requires no environment variables. Include no real values, credentials, or unused service settings (depends on T004, FR-008).

### Tests for User Story 3

- [X] T018 [US3] Use `git check-ignore` against representative `.env`, local variants, virtual-environment files, caches, coverage, and build output. Verify that `.env.example` and `uv.lock` remain trackable and scan the example and feature diff for secrets (depends on T007, T016, T017, FR-008, FR-009, SC-004).
- [X] T019 [US3] Run the `README.md` sequence in a fresh environment with no product credentials or running services. Verify that an authorized run of `.github/workflows/quality.yml` passes with no product credentials or services configured. Reuse T014's passing hosted run if it covers the same final revision and those conditions are confirmed. Otherwise, obtain separate authorized hosted evidence. Record the local and hosted results separately (depends on T014, T018, FR-008, SC-004).

## Final Phase: Polish and Cross-Cutting Concerns

- [X] T020 Follow `README.md` alone from a clean checkout. Complete the full check sequence and locate instructions for formatting, dependency updates, and local configuration. Record missing or misleading steps and correct only the developer guide as needed (depends on T013, T018, FR-010, SC-005).
- [X] T021 Reconcile the per-platform and hosted evidence with [spec.md](spec.md#measurable-outcomes) and [quickstart.md](quickstart.md#record-acceptance-evidence). Link actual command outputs or CI run references to each criterion and identify unrun checks with reasons. Review the Git diff for out-of-scope files, secrets, and leftover probes. Resolve constitutional violations before human review and merge (depends on T009, T010, T014, T019, T020, SC-001?SC-005).
  - **Final-revision evidence.** Record the candidate revision and relevant inputs for each result. Recheck evidence after the last implementation or README correction, including T020. If `pyproject.toml`, `uv.lock`, or interpreter configuration changed after setup or lock verification, rerun the affected checks. If the README, workflow, check configuration, or checked files changed, repeat command parity and the affected checks. Require clean local and hosted quality results for the same implementation tree. A documentation-only final revision still needs its own passing hosted run before merge.
  - **Revised scope.** Reconcile SC-003 using the passing hosted baseline and the five recorded local failure probes. T015 remains open solely for the deferred hosted repetitions and is outside this acceptance review.

## Dependencies & Execution Order

### Phase Dependencies

- Complete T001?T004 before story work. In US1, follow T005 ? T006 ? T007, then perform
  package and lock verification with T008?T010.
- US2 can begin when T007 completes. T012 and T013 can proceed together after T011.
  T014 needs both of them and the package verification from T008. T015's hosted follow-up is deferred.
- US3 can start its configuration after T004. T018 needs the lock and both configuration
  files. T019 reuses the quality baseline from T014.
- T020 needs the guide and environment rules. T021 requires the remaining verification
  evidence, including T019 and T020.

### User Story Dependencies

US1 supplies the package and locked toolchain. US2 proves the quality checks using those
artifacts. US3 supplies the safe configuration files independently and verifies its
credential-free contract once the quality checks are available.

### Within Each User Story

Create the package test before the package. Run the normal checks on a clean baseline before
testing negative cases. Use separate disposable workspaces for lock, import, and quality probes
so one intentional failure cannot mask another. Early sync and test runs can use a disposable
workspace until repository ignore rules are in place.

### Parallel Opportunities

| Work | When |
|---|---|
| T001 interpreter pin and T002 project metadata | Immediately. The tasks edit separate files. |
| T009 clean setup comparison and T010 lock failure probes | After T007, using separate disposable copies of the same manifest, package, and lock. |
| T012 CI workflow and T013 developer guide | After T011, using the approved quickstart command sequence. |
| T016 ignore rules and T017 configuration example | After T004. The tasks edit separate files and can proceed alongside US1. |

## Implementation Strategy

### MVP First

Deliver US1 as the first verifiable increment. The complete harness also requires US2 and US3,
the documented quality sequence, and the final acceptance evidence.

### Incremental Delivery

Set up the locked package and prove installation. Add identical local and hosted quality checks.
Verify credential-free operation and finish the README walkthrough before review.

### Parallel Work

Separate authors can work on the interpreter pin and package metadata, then on the workflow
and developer guide. Assign the ignore rules and example separately once setup is complete.
Consolidate verification outcomes in T021.

## Notes

- **Verified during task generation** ? The task list is traceable to FR-001 through FR-010
  and SC-001 through SC-005. Versions were checked against the approved plan.
- **Verified locally** ? The eight README commands passed in the Windows working tree and in
  two fresh environments each on Windows x86-64 and Ubuntu 26.04 x86-64 under WSL. Installed
  versions matched within each platform (14 distributions on Windows and 13 on Ubuntu).
  The manifest and lock remained unchanged. On both platforms, the missing-package test failed
  with exit 1, and both missing and stale locks were rejected by the lock check and locked sync
  with exit 1. No lock was created or rewritten.
- **Verified locally** ? Ruff lint and formatting and strict Mypy passed. Pytest passed one
  isolated package installation test. Five disposable Windows probes reached the intended
  gates. Lint, formatting, typing, and the failing test each exited 1. Empty collection exited
  5. The environment and Git ignore checks passed for 16 ignored paths, and both
  `.env.example` and `uv.lock` remained trackable. Static comparison confirmed all eight
  commands in the README, quickstart and workflow, with no configured product credentials or
  services in the workflow.
- **Verified hosted baseline** ? [Quality run 49137811775](https://github.com/krzysztofgarnys/eshopi-agent/actions/runs/49137811775)
  passed all eight checks on the pull request for `a8e5a9b`. The tested source tree matched the
  locally verified harness. The workflow required no product credentials or running services.
  This run supports T014, T019, and the hosted baseline portions of SC-003 and SC-004.
- **Accepted technical debt** ? The five hosted failure probes were explicitly deferred.
  T015 stays open for this follow-up. The five successful local failure checks above remain
  the required failure evidence for revised SC-003.
- **Revised acceptance review (T021)** ? SC-001 and SC-002 are supported by the repeated local
  installs and lock and package probes above. SC-003 is supported by all eight local checks,
  the five isolated local failures, and the hosted baseline on the same implementation.
  SC-004 is supported by local ignore and credential checks and the credential-free hosted run.
  SC-005 is supported by the clean README walkthrough. All eight local checks passed again
  during this review. The harness implementation and lock remained unchanged. The final
  documentation revision requires its own CI result before merge.
- Use only the planned harness files. Obtain explicit authorization before any commit, push,
  or merge. Require human review before merging.
