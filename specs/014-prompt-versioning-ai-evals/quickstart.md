# Verification Quickstart: Prompt Versioning & AI Evals

Use the locked environment and a disposable database for this verification.

## 1. Check baseline behavior and permissions

Use the [disposable PostgreSQL setup](../../docs/e2e-test-plan.md), protected
E2E profiles, and the locked uv environment. Apply
the migration and updated grants before starting a Worker that expects prompt
versions. Verify upgrade with populated Feature 013 rows and verify a clean
installation. Use the existing test database for integration tests.

```powershell
uv sync --locked
uv run --locked --no-env-file ruff check src tests
uv run --locked --no-env-file ruff format --check src tests
uv run --locked --no-env-file mypy src tests
uv run --locked --no-env-file pytest
uv run --locked --no-env-file pytest -m postgres
```

Verify that both seeded versions reproduce the existing request instructions
and preserve reply language and question handling. Check a pre-feature row,
a never-selected row, a classification retry across activation and restart,
and uncertain reply dispatch. Expect exact version pins, unchanged outcome
semantics, and no replay. In the existing protected administrator session,
inspect only the chosen execution ID, prompt version label, and Feature 013
outcome metadata when gathering evidence. Exercise administrator, Worker, Bot, mailbox
credential-operator, and PUBLIC grants with actual test principals. Verify
the Worker can read the selected instructions and write a permitted pin
under its current claim, while application roles cannot change prompt
versions, activation history, or reports. Covers SC-001 and SC-005.

## 2. Verify evaluation and comparison

Automated checks use provider doubles. Exercise all classification labels,
abstention, summary constraints, and zero classification judge calls.
Exercise initial reply and AI revision with verified facts, an acceptable
paraphrase, an unsupported claim, an omitted answer point, and an irrelevant
reply. Include safety-only and malicious synthetic fixtures. Assert each
eligible reply uses one judge call with the independent model and versioned
judge instructions. Verify invalid, incomplete, refused, or timed-out judge
responses, a provider outage, and exhausted run limits. No case may turn an
unevaluated result into a pass. Inspect reports for safe evidence only and
prove that evaluation opens no mailbox, Telegram, or SMTP path. Compare
controlled baseline and candidate results with an improvement, regression,
and unchanged case. Confirm that canonical inputs reproduce the same SHA-256
identities even when object keys are reordered. Change a case expectation,
safety designation, or judge instruction or rubric while retaining its
declared ID and verify rejection before provider calls. With new valid content
identities, check that reports cannot be compared with the old identities.
Verify that missing required identities and mismatched model settings also
block eligibility. Covers SC-002, SC-003, and SC-005.

An optional live smoke uses an approved test provider project and synthetic
datasets only. In a dedicated administrator PowerShell terminal, load the
provider-only projection of the protected E2E Worker profile. Then load the
disposable owner DSN using the protected helper in the
[E2E administrator setup](../../docs/e2e-test-plan.md#2-inject-protected-settings-migrate-and-grant-access).
Set `$candidateFile` to a reviewed, credential-free instructions file and
`$approvedJudgeModel` to an approved model with structured output support.

```powershell
.\scripts\setup-env.ps1 -Role Worker -Environment E2E -EvalProviderOnly
$env:ESHOPI_DATABASE_URL = New-E2EDatabaseUrl -Role eshopi_e2e_admin -Database eshopi_e2e
$inventory = uv run --locked --no-env-file python -I -m eshopi_agent.prompt_ops list --capability reply | ConvertFrom-Json
$replyDataset = $inventory.datasets[0]
$baselineActivation = $inventory.activation_id
$candidateVersion = 'smoke-candidate-v1'
uv run --locked --no-env-file python -I -m eshopi_agent.prompt_ops register --capability reply --version $candidateVersion --instructions-file $candidateFile
$baseline = uv run --locked --no-env-file python -I -m eshopi_agent.prompt_ops evaluate --capability reply --version $inventory.active_version --dataset $replyDataset --judge-model $approvedJudgeModel | ConvertFrom-Json
$candidate = uv run --locked --no-env-file python -I -m eshopi_agent.prompt_ops evaluate --capability reply --version $candidateVersion --dataset $replyDataset --judge-model $approvedJudgeModel | ConvertFrom-Json
$baselineRun = $baseline.run_id
$candidateRun = $candidate.run_id
uv run --locked --no-env-file python -I -m eshopi_agent.prompt_ops compare --baseline-run $baselineRun --candidate-run $candidateRun
```

Expect one run ID per invocation and per-case comparison results. Stop if either
run is incomplete or the comparison is ineligible. Repeat with
`--capability classification` and omit `--judge-model`. Use controlled fixtures for
exact verdict assertions. See the [operator contract](contracts/prompt-ops.md)
for failure output.

## 3. Verify manual activation and restoration

On the disposable database, attempt to activate using incomplete, failed-safety,
mismatched, and stale reports, including reports whose referenced definitions
cannot be reverified. Expect zero transitions. Activate a candidate
with complete comparable evidence and passing safety checks. Confirm the new
version is selected only for future selections of its own capability. Run
concurrent activation requests against the same prior activation ID and verify
one transition. Replay the losing and winning requests. Restore the earlier
version explicitly against the new activation ID and verify audit attribution,
preserved historical prompt links, and unchanged draft and send approvals.
Verify that each committed audit row records database transition time at
insertion after validation, including a request that waits on the activation
lock. Verify that a rolled-back request leaves no audit row.
Covers SC-004 and SC-005.

```powershell
uv run --locked --no-env-file python -I -m eshopi_agent.prompt_ops activate --capability reply --expected-activation $baselineActivation --baseline-run $baselineRun --candidate-run $candidateRun
$active = uv run --locked --no-env-file python -I -m eshopi_agent.prompt_ops list --capability reply | ConvertFrom-Json
uv run --locked --no-env-file python -I -m eshopi_agent.prompt_ops restore --capability reply --expected-activation $active.activation_id --version $inventory.active_version
```

Record only safe run IDs, case counts, verdicts, and outcomes. Close the
dedicated terminal to discard process credentials after verification.

## Local verification results

| Criteria | Automated evidence |
| --- | --- |
| SC-001 | Migration, grant, and worker integration tests verified exact baseline instructions, an unchanged legacy row, classification retry across activation, and reply dispatch attribution. |
| SC-002 | Synthetic provider tests verified deterministic classification, structured reply verdicts, isolated judge configuration, content identity validation, and no provider calls for modified definitions under an old identity. |
| SC-003 | Operator and comparison tests verified paired deltas, rejection of missing required verdicts or mismatched identities, and unchanged activation state after evaluation and comparison. |
| SC-004 | PostgreSQL tests verified one successful concurrent activation, database insertion time after waiting on the capability lock, rollback, stale request rejection, and explicit restoration. |
| SC-005 | The full unit and disposable PostgreSQL suites covered credential loading, runtime grants, classification, drafting, feedback, confirmation, and recovery. |

The pinned uv setup, lock check, Python version, lint, formatting, and type
checks passed. The unit suite passed 289 tests and the PostgreSQL suite passed
68 tests. Gitleaks found no leaks in the tracked and unignored working tree.

The installed operator command was also checked on a fresh disposable database
for both capabilities.

## Confirmed manual E2E results

Read-only PostgreSQL checks on the existing `eshopi_e2e` database on
2026-12-23 confirmed migration `0012_prompt_versions_evals` and the following
results. Times in this record are UTC.

| Check | Result | Evidence |
| --- | --- | --- |
| Synthetic classification evaluation | Pass | Run `2cd07ffa-dc3f-4c57-a6fa-31ea2ac97e22` completed on `baseline-v1` with 7 case results and 0 judged cases. |
| Synthetic reply evaluations | Pass | Baseline run `b91fd204-b08d-4828-ac01-b6f7ff63b127` and candidate run `8f1ebdbc-f884-4462-ad37-a1cbfd2bce53` both completed with 5 case results and 3 judged cases each. Activation recorded both runs as its comparison evidence. |
| Manual reply activation and rollback | Pass | Transition `3` activated `e2e-88305d818296419fa118d0167500ac2b` at 19:14:53.960376. Transition `4` restored `baseline-v1` at 19:23:03.916659. The active reply version was `baseline-v1` when checked. |
| Draft trace after rollback | Pass | Reply request `d8a98771-bda0-48f7-8a11-d28a5dba475b` completed during the candidate's active window. Draft `ccec433b-2a80-412c-82e9-e5e67494690c` was open, its generation record still pinned the candidate, and the draft had 0 outbound jobs. |

### Known issue

Interrupted classification evaluation `1853505b-7ed0-4e7c-bcc7-0beda4216bd8`
remained `running` with a null `finished_at` and 0 recorded cases. This state
is ineligible for activation. Investigate how interrupted invocations should
be identified or finalized in a follow-up.
