# Research Decisions: Prompt Versioning & AI Evals

## Pin in the existing submission transactions

**Decision** — Add nullable prompt references to the Feature 013 rows. Select or
reuse a version in `PostgresStore.begin_classification` and
`PostgresReplyWorker.dispatch`. Return immutable instructions only after commit.
Seed byte-equivalent instructions from the existing adapter constants and preserve
the reply adapter's language and question-handling suffixes.

**Rationale** — The existing fences already enforce live grant, lease, and claim
ownership. Classification deferral and retry change attempt metadata, while reply
recovery treats dispatched work as uncertain. Keeping the pin distinct from the
attempt observations preserves both behaviors. The initial migration leaves old
rows null. See the [Feature 013 data model](../013-execution-evaluation-feedback/data-model.md).

**Alternatives considered** — A separate event stream or a lookup on each retry
would add duplicate state or allow attribution to drift after activation.

## Reuse the reply adapter's existing client for one structured judge call

**Decision** — Add a judge operation on the existing reply adapter and use the same
run-owned `AsyncOpenAI` client for reply generation and judging. Pass a required,
nonsecret `--judge-model` for reply evaluations. Use one checked-in judge prompt
revision separate from generation instructions, `responses.parse`, and a strict
three-field Pydantic result. Preserve the fixed provider origin, disabled redirects
and environment proxy inheritance, `store=False`, per-call timeouts, disabled
client retries, and absence of tools.

**Rationale** — Both existing email adapters use these transport and structured
output patterns. Judge the rendered draft after deterministic validation so the
input reflects the approved facts and language behavior the user would see.
The existing reply path maps transport errors and invalid content to the same
absence of a reply. Add an outcome-aware internal path for evaluation, with the
existing public production methods continuing to map outcomes exactly as today.
Apply the same distinction to ambiguous provider failure categories in classification.

**Alternatives considered** — A separate API key, judge-only process, configurable
prompt orchestration layer, or multiple evaluators would add operational setup for
the same three MVP verdicts.

## Keep evaluation local to the operator invocation

**Decision** — Use the existing protected database-owner context and an operator
command in the application package. Add a provider-only mode to `setup-env.ps1`
that reads the existing Worker provider key and model from protected storage,
preserving the legacy Worker key fallback. Load the protected database-owner
connection separately after the provider-only mode clears stale settings. The
command uses the database's authenticated role as the audit actor. Provider
authorization comes from the operator's approved environment and explicit
evaluation invocation.

**Rationale** — The [E2E runbook](../../docs/e2e-test-plan.md) already documents
an isolated owner session and secure input. Normal Worker loading would also
inject the Telegram token, Worker DSN, and Fernet key and run live preflight.
Provider-only loading uses the same protected secrets while keeping that
operational context out of the evaluation process.

**Alternatives considered** — Reusing the Worker or mailbox credential-operator
database role for prompt changes would widen its privileges. Reusing the
existing owner context avoids provisioning another credential or background
process. Direct database-owner maintenance remains under the existing trusted
administrative boundary.

## Store reviewed cases in source and results in PostgreSQL

**Decision** — Package immutable, reviewed synthetic datasets and judge prompts
with SHA-256 content identities over canonical definitions. Use the verified
identity as the revision ID. Use one PostgreSQL report row per run,
with bounded structured case results. Use the append-only activation history
to derive the active version. Serialize writes per capability by locking its
immutable seed version row before reading the current activation. Record the
transition at audit insertion using the database clock within that transaction.

**Rationale** — Existing classification tests have a 16-case labelled pilot
set and adversarial cases. Existing reply tests already exercise rendering,
approved facts, language, and revision behavior. A 24-case limit per capability
leaves room for safety cases. Forty-eight calls cover generation plus a judge
for every reply case. A 300-second deadline prevents a slow provider from
holding the operator indefinitely. Fair comparison uses the same fixture,
model settings, and judge content, with visible uncertainty about any absent
provider-reported model identity. A content-addressed revision detects edits
under a stale ID and avoids a second revision registry. The insertion timestamp
stays atomic with the transition and needs no PostgreSQL commit-time tracking.

**Alternatives considered** — Revision labels alone cannot detect reused
identities with changed definitions. A database dataset editor, imported
report files, or per-case scheduling would expand the on-demand MVP.
