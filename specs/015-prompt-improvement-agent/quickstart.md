# Verification Quickstart: Prompt Improvement Agent

Use the locked environment, the [disposable PostgreSQL setup](../../docs/e2e-test-plan.md), and synthetic provider doubles for deterministic verification. The PostgreSQL suite tests the improvement migration on a fresh database and a populated Feature 014 installation.

```powershell
uv sync --locked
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

Run the existing `evaluate` command for the active reply prompt on a packaged revision with the same generation and judge settings, or supply `--feedback-grant` for one authorized test reply scope with a retained negative rating. Set `$reviewedDataset` to the packaged revision ID and `$approvedJudgeModel` to the approved judge model.

```powershell
$inventory = uv run --locked --no-env-file python -I -m eshopi_agent.prompt_ops list --capability reply | ConvertFrom-Json
$result = uv run --locked --no-env-file python -I -m eshopi_agent.prompt_ops improve --capability reply --dataset $reviewedDataset --judge-model $approvedJudgeModel --approve-provider-processing | ConvertFrom-Json
$after = uv run --locked --no-env-file python -I -m eshopi_agent.prompt_ops list --capability reply | ConvertFrom-Json
$after.activation_id -eq $inventory.activation_id
```

With eligible evidence and a valid proposal, expect one candidate, two run IDs with matching dataset revisions, and an unchanged activation ID. If the measured result is a tie, expect **No improvement demonstrated**. With no negative signal, expect `insufficient_evidence` and no candidate. Use the deterministic PostgreSQL regression to verify the extended-suite correction and uncovered-theme output regardless of live provider behavior.

For a separate explicit activation exercise on the disposable database, use the captured activation ID and exact linked pair with the existing command in the [operator contract](contracts/prompt-improvement.md).

## Verification record

The locked Python 3.13.18 QA sequence passed dependency, lint, formatting, and
type checks. The unit suite passed 315 tests. The disposable PostgreSQL suite
passed 72 tests, including the upgrade from Feature 014, stale activation
denial, and the historical feedback regression. Gitleaks found no leaks in
tracked and unignored workspace files. The extended revision in that
regression is a test fixture. A packaged extension requires human case and
association review. The live provider smoke is pending.
