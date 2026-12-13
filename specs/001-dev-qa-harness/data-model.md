# Configuration Model: Development and QA Harness

The harness defines configuration artifacts and check results. It introduces no application
entities, database schema, migrations, or external interface contracts.

| Artifact | Role | Validation |
|---|---|---|
| `.python-version` | Exact project interpreter | Clean environments run CPython 3.13.18. |
| `pyproject.toml` | Package metadata, supported Python series, build backend, dev tools, and check rules | The runtime dependency list is empty. The pinned development and build choices match the plan. |
| `uv.lock` | Resolved dependency versions and applicable platform markers | Lock validation agrees with the manifest. Clean locked installs leave the file unchanged. |
| Local environment | Installed interpreter, package, and applicable locked tooling | Repeated clean setups agree per platform. The isolated test succeeds only when the package is installed. |
| `.gitignore` and `.env.example` | Local-only file policy and configuration example | Representative local files are ignored. The tracked example has no credentials, and checks require no settings. |
| README and CI workflow | Ordered quality commands and their outcomes | Commands and settings match. Every required failure propagates to the job result. |

An intentional dependency change updates the manifest and lock together. A normal setup or
verification run reads them and fails if they are missing or inconsistent. Check outputs are
reported by the individual tools and the CI job. No application data is persisted.
