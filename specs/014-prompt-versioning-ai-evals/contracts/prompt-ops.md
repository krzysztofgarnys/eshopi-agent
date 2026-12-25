# Operator Command Contract: Prompt Versioning & AI Evals

## Invocation

Use `uv run --locked --no-env-file python -I -m eshopi_agent.prompt_ops`.
All subcommands verify the configured PostgreSQL connection uses the existing
deployment table owner. The database supplies the actor for audit. The command
accepts no secrets as options. Only `evaluate` opens an existing provider client.

| Subcommand | Inputs | Outcome |
| --- | --- | --- |
| `list` | `--capability classification\|reply` | Show immutable versions, the active version and activation ID, and the available packaged dataset revisions. |
| `register` | `--capability`, `--version`, `--instructions-file` | Register reviewed instruction text as an immutable version. Reject duplicate labels and invalid or unsafe input. Print only safe identifiers. |
| `evaluate` | `--capability`, `--version`, `--dataset`, plus `--judge-model` for `reply` | Verify the packaged SHA-256 identities, run the selected synthetic cases on demand, and persist the verified identities in the report. Requires the existing protected `OPENAI_API_KEY` and generation `OPENAI_MODEL`. The judge model is independent and uses the same client and key. |
| `compare` | `--baseline-run`, `--candidate-run` | Read reports, match required content identities, and show comparability, safety eligibility, counts, case changes, and reply verdicts by criterion. Surface incomplete evidence with safe reasons. |
| `activate` | `--capability`, `--expected-activation`, `--baseline-run`, `--candidate-run` | Recheck the comparison, packaged content identities, and candidate safety in a single transaction. Make the tested candidate active only on this explicit operator action. |
| `restore` | `--capability`, `--expected-activation`, `--version` | Explicitly restore a version previously active for this capability. |

Successful commands return zero. Invalid options, denied access, stale or
ineligible mutations, and incomplete evaluations return nonzero with a safe
reason and run ID when available. A completed evaluation with scored failures
still returns a report. A comparison can be displayed even when ineligible.
Reuse the deployment's protected process environment for the DB connection.
Runtime principals and the mailbox credential operator cannot use these commands
to modify prompts or evidence.

`--dataset` takes the packaged dataset revision ID printed by `list`. Required
revision identities use the [SHA-256 format](../data-model.md#content-identities).
A mismatched packaged definition causes a safe failure before provider calls.
Successful activation and restoration record the database transition time in
the same transaction as the audit row.

## Judge Request and Result

Use the existing reply adapter's client and the independently supplied judge
model. Store the verified SHA-256 identity of the separate evaluation prompt with the
run. The only model input is that prompt plus the bounded synthetic scenario,
verified facts, expected points, and rendered reply. The judge cannot see
baseline/candidate labels, provider secrets, or operational identifiers.

Require a completed response parsed against a strict schema with exactly these
three required fields and no other fields. All values are the literals
`pass` or `fail`.

```json
{
  "correctness": "pass",
  "completeness": "fail",
  "relevance": "pass"
}
```

An eligible reply has at most one judge request. Missing or extra fields, an
invalid value, refusal, incomplete status, or provider failure leaves the
required verdict unavailable. Record only validated verdicts and safe reason
codes. Classification, safety-only cases, and cases that fail deterministic
validation issue zero judge calls. All requests use the established fixed
provider origin and privacy controls and are subject to the [plan limits](../plan.md#technical-context).
