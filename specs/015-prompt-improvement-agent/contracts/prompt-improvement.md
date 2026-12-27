# Operator Contract: Prompt Improvement

Extend the protected Feature 014 module with one subcommand.

```text
python -I -m eshopi_agent.prompt_ops improve --capability classification|reply
    --dataset REVIEWED_REVISION [--judge-model APPROVED_MODEL]
    [--feedback-grant REPLY_AI_GRANT_UUID] --approve-provider-processing
```

- Use a packaged revision for the selected capability. Reply requires the existing judge-model option. Classification uses deterministic evaluation.
- `--feedback-grant` explicitly selects one currently authorized reply scope for retained structured negative ratings. It is valid only for reply. Historical ratings require the original, still-valid reply and monitor grants and exact attribution to the baseline. Draft-content expiry leaves eligible structured ratings available under the existing audit policy. Without the option, use eligible synthetic evaluation failures and report the absent feedback scope. The option never grants mailbox or comment access.
- `--approve-provider-processing` is the authorized owner's explicit opt-in for the invocation's selected capability, evidence scope, and models. Load the generation model and key through the existing protected provider-only setup. The owner selects the approved judge model for reply. Validate the settings before use and capture them for the whole run. An absent opt-in or invalid provider configuration yields zero model calls. Recheck owner authority and the invocation's authorization immediately before each proposal, generation, or judge call, using short database checks outside provider transactions.
- An authorized invocation emits one final safe JSON result. Operator input errors and authorization denials use the existing safe CLI error path. Exclude source identifiers, secret values, proposal text, and raw provider output.

The result includes the request ID, capability, captured baseline version and activation, candidate version if registered, and available evaluation IDs and verified dataset revisions. A stored comparable pair includes pass counts, the common denominator, individual case changes, applicable criterion verdicts, safety results, and available coverage gaps. Stable reason codes explain unavailable or incomplete results.

For a verified selected reply revision, `uncovered_feedback_themes` lists observed, still-authorized predefined reason codes without a reviewed association to a case in that revision, in sorted order. A full-pass comparison can still list uncovered themes. A missing reason contributes an unknown-cause gap. If the selected revision cannot be verified, report that coverage is unavailable.

| Result | Operator-visible meaning |
| --- | --- |
| `consider_activation` | Complete, current, compatible evidence shows a gain with passing candidate safety and zero regressions. |
| `no_improvement` | **No improvement demonstrated.** The current, comparable pair shows no measurable gain, including a tie where both versions pass every case and criterion. |
| `keep_baseline` | A comparable result shows a gain alongside a regression or safety failure. Report negative findings on any comparable result, including one without gains. |
| `insufficient_evidence` | No eligible scoped negative rating or scored failure. |
| `proposal_rejected` | Proposal was refused, unsafe, invalid, or unchanged. |
| `inconclusive` or `failed` | Required evidence is incomplete, incompatible, unauthorized at use, or stale, or an operation could not finish. Report safe identifiers already available. |

Exit successfully when a recommendation or insufficient-evidence outcome is returned. Use a nonzero exit for rejected or failed invocations and inconclusive results that cannot be used as evidence. Feature 014's commands and their output formats remain available.

The improvement command leaves active selection unchanged. An authorized operator who chooses to activate uses the existing explicit `activate` command with the captured activation ID and exact linked pair. The transaction checks provenance for improvement candidates and applies the existing [Feature 014 activation contract](../../014-prompt-versioning-ai-evals/contracts/prompt-ops.md).
