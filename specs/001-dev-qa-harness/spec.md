# Feature Specification: Development and QA Harness

**Feature Branch**: `001-dev-qa-harness`

**Created**: 2026-12-12

**Status**: Draft

**Input**: Establish a reproducible Python development and quality assurance harness using the
approved technical guidance. Scope is limited to development infrastructure.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Set up a reproducible environment (Priority: P1)

As a contributor, I can follow the repository documentation from a clean checkout and get the
same project interpreter version and locked dependency versions as CI on supported platforms.

**Why this priority**: Contributors need a repeatable baseline before quality results can be trusted.

**Independent Test**: Follow the documented setup twice in fresh environments for the same
supported platform. Compare the interpreter and installed dependency versions, then run the
installed-package verification.

**Acceptance Scenarios**:

1. **Given** a clean checkout and the documented bootstrap prerequisites, **When** a contributor
   follows the setup instructions, **Then** the expected interpreter and locked dependencies are
   installed without changing the committed dependency records.
2. **Given** declared dependencies that no longer match the committed dependency record, **When**
   the contributor or CI runs the normal setup or lock verification, **Then** it fails without
   silently resolving new versions or rewriting the lock.
3. **Given** a prepared environment, **When** package verification runs from outside the checkout
   without a custom import path, **Then** it imports the installed project package. If the package
   is absent, verification fails.

---

### User Story 2 - Get matching quality results locally and in CI (Priority: P1)

As a contributor, I can run the same checks as CI and use their results to fix problems before review.

**Why this priority**: A passing result is useful only when required checks run and violations fail
the job.

**Independent Test**: Compare the local and CI check lists, then introduce one controlled violation
at a time in disposable copies.

**Acceptance Scenarios**:

1. **Given** the same source revision and locked tool versions, **When** the contributor runs the
   documented quality commands and CI runs them for review, **Then** both apply the same rules to
   the same project sources and tests.
2. **Given** a lint violation, formatting violation, type error, or failing test, **When** the
   corresponding required check runs, **Then** it returns a failure locally and the CI job fails.
3. **Given** that no tests are discovered, **When** the automated test check runs, **Then** it fails
   locally and in CI.

---

### User Story 3 - Work without live credentials (Priority: P2)

As a contributor, I can set up and check the project without creating service accounts or supplying
real credentials, and I can keep local configuration out of version control.

**Why this priority**: A credential-free baseline makes onboarding easier and keeps routine checks
independent of live integrations.

**Independent Test**: Run all checks in a fresh environment with no service credentials configured,
then verify that representative local configuration paths are ignored and the example is trackable.

**Acceptance Scenarios**:

1. **Given** a clean checkout with no real credentials and no running application services, **When**
   a contributor or CI follows the documented commands, **Then** setup and all required checks run
   without contacting live product integrations.
2. **Given** a credential-free configuration example and local configuration files, **When** Git
   evaluates the paths, **Then** the example can be tracked and the documented local files are
   ignored.

### Edge Cases

- A missing or stale dependency lock must fail locked setup without an implicit update.
- A missing package installation must fail package verification even if source files exist.
- An empty or undiscoverable test suite must produce a failing check.
- If the required interpreter or bootstrap tooling is unavailable, the setup instructions must
  identify the prerequisite and explain how to install it before proceeding.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The repository MUST declare one supported Python minor version and a consistent
  interpreter patch version for documented local setup and CI.
- **FR-002**: The project MUST track locked direct and transitive dependencies and install from
  that lock. The ordinary setup and quality paths MUST reject a missing or stale lock and MUST
  NOT rewrite it.
- **FR-003**: The harness MUST install a minimal project package and verify that it imports from
  an environment outside the checkout without a custom import path.
- **FR-004**: The harness MUST provide separate automated lint and formatting verification. Each
  check MUST fail on its own violations without changing source files.
- **FR-005**: The harness MUST apply strict static type checking to project sources and tests and
  fail on type errors. It MUST NOT suppress missing-import errors globally.
- **FR-006**: The harness MUST discover and run automated tests, fail on failed tests or empty
  discovery, and include a test of the installed-package behavior. Tests whose only purpose is
  to make the suite nonempty MUST NOT be included.
- **FR-007**: CI MUST run locked setup and all required quality checks on pull requests and pushes
  to the default branch. The local instructions and CI MUST use the same commands, rule settings,
  and locked quality tools. Any required check failure MUST fail the CI job.
- **FR-008**: Setup and quality checks MUST run without real credentials, a running database, or
  live product integrations. The tracked configuration example MUST contain no secrets.
- **FR-009**: Version-control ignore rules MUST exclude documented local environment files,
  virtual environments, caches, coverage output, and build artifacts while allowing the
  configuration example and dependency lock to be tracked.
- **FR-010**: Developer documentation MUST cover prerequisites, clean setup, quality commands,
  formatting fixes, deliberate dependency updates, and safe local configuration.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Two fresh setups per supported platform reproduce the same declared interpreter
  patch and 100% of dependency versions applicable to that platform. Both leave the tracked
  dependency records unchanged. A missing lock and a stale lock each fail validation.
- **SC-002**: Package verification passes with the installed package and fails without it in an
  isolated process started outside the checkout.
- **SC-003**: Local quality checks and hosted CI pass on the same clean implementation.
  Each of five isolated failures independently causes a nonzero local result at its intended
  gate. The cases are a lint violation, formatting violation, type error, failed test, and no
  tests discovered. Hosted repetitions of the five failure probes are deferred as accepted
  technical debt. The requirement for hosted checks to fail on violations remains in effect.
- **SC-004**: One fresh local setup and one CI run complete with zero real credentials and zero
  running product services. Every documented local-only example path is ignored, and the
  credential-free example and lock remain trackable.
- **SC-005**: A contributor can complete setup, run the full quality suite, and locate the
  dependency-update and local-configuration instructions from the README alone.

## Assumptions

- The approved harness plan is technical guidance. The exact tool and interpreter patch releases
  are recorded during implementation planning.
- Windows local development and Linux CI are the initial validation environments. Package
  downloads may require access to public distribution services during bootstrap.
- The [architecture](../../docs/architecture.md) and [constitution](../../.specify/memory/constitution.md)
  provide project constraints. Application workflows, service provisioning, integrations,
  database schemas, and business logic are outside this feature.
