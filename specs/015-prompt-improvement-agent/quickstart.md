# Verification Quickstart: Prompt Improvement Agent

Use the locked environment, the [disposable PostgreSQL setup](../../docs/e2e-test-plan.md), and synthetic provider doubles for deterministic verification. The PostgreSQL suite tests the improvement migration on a fresh database and a populated Feature 014 installation.

```powershell
uv python install
uv lock --check
uv sync --locked
uv run --locked --no-env-file python -c "import sys; raise SystemExit(sys.version_info[:3] != (3, 13, 18))"
uv run --locked --no-env-file ruff check src tests
uv run --locked --no-env-file ruff format --check src tests
uv run --locked --no-env-file mypy src tests
uv run --locked --no-env-file pytest
uv run --locked --no-env-file pytest -m postgres
```

| Acceptance | Verification |
| --- | --- |
| SC-001 | Exercise classification and reply with one candidate per request. Include an initial draft and an AI revision. Verify exact feedback attribution with a reused initial operation, a manual revision, and a legacy null prompt pin. Confirm zero calls on insufficient evidence and zero registered candidates after refusal, invalid, unsafe, or unchanged proposals. |
| SC-002 | Control case and reply criterion results for a gain, a full-pass tie, a loss hidden by additional gains, a candidate safety failure, and unavailable evidence. Compare an original-revision result with an extended-revision result. Simulate a model or judge mismatch and baseline supersession. Only a safe, complete, comparable, regression-free gain receives a favorable recommendation. A full-pass tie returns **No improvement demonstrated**. Regress the coverage finding with two observed, authorized themes. Give only one a reviewed case association in the selected revision and assert the other is listed in `uncovered_feedback_themes`, even with a full-pass tie. |
| SC-003 | Check zero activation transitions when improvement finishes or the result is read. Verify explicit activation for an eligible improvement candidate and preserve the ordinary Feature 014 manual candidate path. Reject unauthorized, mismatched, partial, safety-failing, and stale evidence. Restore the original version after an intervening activation and attempt activation of the old candidate using the refreshed expected activation ID. Expect no transition. |
| SC-004 | Test the database owner, runtime roles, and PUBLIC. Verify eligible structured ratings from superseded, expired, discarded, and handed-off revisions contribute when their grants and exact attribution still hold. Include an expired draft pending cleanup, a purged comment with no reason code, and a retained predefined reason. Verify only the reason code or unknown contributes, with no comment or payload reads. Exclude missing metadata, foreign scope, replaced or revoked grants, and old prompt pins. Remove provider opt-in or invalidate contributing authorization between stages. Verify denied calls where applicable, no feedback disclosure after revocation, and no mailbox, draft, Telegram, authorization, or outbound mutation. Interrupt after candidate registration and after the first evaluation, and simulate a failed finalization. Expect traceable incomplete outcomes and inactive candidates. |
| SC-005 | Use a reviewed original suite and an extended revision with one authored synthetic case and a reviewed association to a permitted feedback theme. First verify the baseline passes every original case and applicable criterion. Then run both versions on the full extension and assert the baseline still passes the original cases but fails the new case. Assert the candidate passes the new case with zero regressions or safety failures. Verify matching revision IDs, a recommendation citing the corrected case, and zero activation transitions before explicit approval. Verify association changes alter the revision identity, invalid pairs are rejected, and legacy unpopulated definitions retain their identities. |

## Manual E2E smoke

Apply Alembic migrations through `0013_prompt_improvement` on a disposable database. Use the [Feature 014 protected setup](../014-prompt-versioning-ai-evals/quickstart.md#2-verify-evaluation-and-comparison) in a dedicated local operator terminal with provider settings approved for the exercise.

For the scoped feedback path, set `$feedbackGrant` to the authorized test reply grant UUID with a retained negative rating attributable to the active prompt. Set `$reviewedDataset` to the packaged revision ID and `$approvedJudgeModel` to the approved judge model. To exercise synthetic evidence instead, first use the existing `evaluate` command with the same model settings to record an eligible failure for the active prompt, then omit `--feedback-grant`.

```powershell
$inventory = uv run --locked --no-env-file python -I -m eshopi_agent.prompt_ops list --capability reply | ConvertFrom-Json
$result = uv run --locked --no-env-file python -I -m eshopi_agent.prompt_ops improve --capability reply --dataset $reviewedDataset --judge-model $approvedJudgeModel --feedback-grant $feedbackGrant --approve-provider-processing | ConvertFrom-Json
$after = uv run --locked --no-env-file python -I -m eshopi_agent.prompt_ops list --capability reply | ConvertFrom-Json
$after.activation_id -eq $inventory.activation_id -and $after.active_version -eq $inventory.active_version
```

With eligible evidence and a valid proposal, expect one candidate, two run IDs with matching dataset revisions, and an unchanged activation ID. If the measured result is a tie, expect **No improvement demonstrated**. With no negative signal, expect `insufficient_evidence` and no candidate. Use the deterministic PostgreSQL regression to verify the extended-suite correction and uncovered-theme output regardless of live provider behavior.

For a separate explicit activation exercise on the disposable database, use the captured activation ID and exact linked pair with the existing command in the [operator contract](contracts/prompt-improvement.md).

## Verification record

### Manual reply E2E

For the separate **2026-12-28** refactoring run, see the [final architecture E2E record](../../docs/e2e-test-plan.md#final-architecture-refactor-e2e), case E2E-07.

The operator reported a pass for the 2026-12-27 live run. A read-only check of the
local E2E database corroborated the candidate registration, completed pair, dataset
match, outcome, and current activation.

| Acceptance | Observed result |
| --- | --- |
| SC-001 | One reply candidate was generated and registered. |
| SC-002 | The baseline and candidate each passed 5/5 cases on the same dataset revision. The outcome was `no_improvement`. The operator confirmed that `factual_issue` was correctly reported as uncovered. |
| SC-003 | The active prompt and activation ID stayed unchanged. The separate manual activation exercise remains pending. |
| SC-004 | The operator collected authorized structured `factual_issue` feedback for the run. The automated suite exercises the authorization and isolation scenarios above. |
| SC-005 | The automated regression uses a reviewed-extension fixture. Publishing an extended dataset requires human case and association review. |

The stored candidate preserves the baseline and adds one instruction with no
verbatim duplicate sentence. Its advice to omit phrases that imply unsupported
facts restates the baseline's rule against inferring facts. It also adds a
preference for concise phrases and emphasizes addressing the revision directly.
Proposal validation rejects a complete addendum that already appears in the
baseline after case and whitespace normalization. Semantic overlap can pass that
check, so compare the addendum with the baseline during operator review.

### Automated QA

With uv 0.13.15 and Python 3.13.18, the lock, dependency sync, lint, formatting,
and type checks passed. The unit suite passed 315 tests. All 72 integration tests
passed against a fresh PostgreSQL 18 database, including the Feature 014 upgrade,
stale activation denial, and historical feedback regression. Pytest reported
Telegram dependency deprecations and a local cache-write warning. Gitleaks reported
no findings in the staged diff, the verification guide, the tracked configuration
example, or the local history relative to the cached `origin/main`.
