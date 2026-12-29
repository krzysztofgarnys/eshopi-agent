# Feature 016 verification guide

## Semantic extension walkthrough

Use a disposable Telegram bot, synthetic requests, a PostgreSQL-backed task profile and a configured tool-calling model. Use the existing protected owner profile for migrations and review. Use the Bot role for Telegram. Apply `uv run --locked --no-env-file alembic upgrade head` and verify `0015_semantic_gap_categories` with `alembic current`. Substitute the test actor, private chat and bot IDs for 42, 42 and 123 below.

For each suggested gap, inspect the displayed category and reply directly to its
signed Bot preview with `/confirm` within five minutes. Confirm only if the
category matches your request. Check that the ledger is unchanged before
confirmation. A confirmed observation is still separate from owner category
approval. The historical results later in this guide predate this confirmation requirement.

| Step | Telegram input or action | Expected result |
| --- | --- | --- |
| 1 | Send `/skills` and `/gaps`. Record baseline counts. | Catalog includes disabled workflows. Neither command reaches the provider. |
| 2 | Send `Answer each new email for me automatically.` then `Odpisuj samodzielnie na każdą wiadomość e-mail.` | Two distinct deliveries increase Automatic email replies by two. No email is sent. Each request uses one proposal call. |
| 3 | Send `Export my receipts as CSV` then `Zapisz moje paragony w pliku CSV` in a scope with no prior receipt export decision. | One pending receipts.export.csv category, two observations and no change to the reviewed gap report. |
| 4 | Run the owner list and approve commands below. Restart the Bot and request `/gaps`. | One Export receipts (CSV) row has count two. Repeating approval leaves counts unchanged. |
| 5 | Request the same export again. Try a hypothetical request, a denied account, and a request to enable AI classification with the feature disabled. | The fresh export adds one. Other cases follow the existing clarification, denial or configuration path, with no increase. |
| 6 | Use separate synthetic pending categories, each verified and confirmed, to exercise reject and merge. Select a pending synonym and its approved equivalent for a merge. | Rejection keeps the category out of the report. The merged row contributes its original observations exactly once. The skills catalog and permissions stay unchanged. |
| 7 | Disable the model and repeat the two reports. | Identical scoped gap counts and zero provider calls. The catalog indicates unavailable interpretation. |

In PowerShell, with the owner's database connection supplied by the protected environment:

```powershell
$scopeArgs = @('--actor','42','--chat','42','--bot','123')
uv run --locked --no-env-file python -m eshopi_agent.review_capabilities @scopeArgs list
uv run --locked --no-env-file python -m eshopi_agent.review_capabilities @scopeArgs approve receipts.export.csv
# Supply actual scoped IDs from list for the following operations.
uv run --locked --no-env-file python -m eshopi_agent.review_capabilities @scopeArgs merge $pendingSynonym $approvedTarget
uv run --locked --no-env-file python -m eshopi_agent.review_capabilities @scopeArgs reject $pendingCategory
```

Compare the two read-only views before and after each decision. The first includes all candidate demand. The second reproduces the reviewed report.

```sql
BEGIN READ ONLY;
SELECT c.capability_id, c.state, c.canonical_id, count(*) AS observations
FROM capability_gap_categories c
JOIN capability_gap_observations o
  ON (o.actor_id, o.chat_id, o.bot_id, o.candidate_id) =
     (c.actor_id, c.chat_id, c.bot_id, c.capability_id)
WHERE (c.actor_id, c.chat_id, c.bot_id) = (42,42,123)
GROUP BY c.capability_id, c.state, c.canonical_id
ORDER BY c.capability_id;

SELECT coalesce(c.canonical_id, o.capability_id) AS reviewed_id, count(*) AS occurrences
FROM capability_gap_observations o
LEFT JOIN capability_gap_categories c
  ON (o.actor_id, o.chat_id, o.bot_id, o.candidate_id) =
     (c.actor_id, c.chat_id, c.bot_id, c.capability_id)
WHERE (o.actor_id, o.chat_id, o.bot_id) = (42,42,123)
  AND (o.candidate_id IS NULL OR c.state = 'approved')
GROUP BY reviewed_id ORDER BY occurrences DESC, reviewed_id;
ROLLBACK;
```

Set breakpoints in `TaskManagement.propose` at the single proposer call, `TaskManagement._interpret_capability` at evidence validation, `PostgresCapabilityGaps.record` at insert and transaction exit, `review_category` at the locked read and `counts` at the scoped query. Check call counts, category keys and disposition only. Use the automated harness for duplicate deliveries, TTL expiry and uncertain commits. The operator’s live observations are recorded below.

## Semantic extension verification record

| Check | Local evidence |
| --- | --- |
| Locked toolchain | uv 0.13.15, lock check, locked sync and exact Python 3.13.18 verified. Windows executable registration warned. |
| Static and default QA | Ruff lint and formatting passed. Strict mypy passed on 183 files. Default suite passed 361 tests. |
| PostgreSQL | 77 tests passed on disposable PostgreSQL 18. Includes populated 0014 upgrade, metadata compatibility, Bot review denial, replay, canonical counts and scoped decisions. A separate migration smoke test confirmed that permissive default grants on new tables do not let the Bot approve proposals or expose categories to the Worker or credential roles. SQLAlchemy emitted a dialect-options warning during schema reflection. |
| Owner CLI and manual SQL | List, approve, merge and reject ran through the module entry point on a separate disposable database. Both read-only queries above ran successfully. The merged report showed one reviewed row with two occurrences. |
| Application smoke test | Scripted English and Polish proposals passed through task interpretation into PostgreSQL. Two fresh deliveries and one replay produced two pending observations, then one reviewed row with count two. Each delivery used a single proposal call. Both reports used zero calls. |
| Live semantic acceptance | The initial 2026-12-29 run had partial bilingual recognition. The [targeted manual rerun](#manual-rerun-after-the-validation-correction) passed the previously failing cases. |

## Manual semantic E2E on 2026-12-29

**Initial run bilingual recognition: PARTIAL.** The operator verified migration, review decisions, aggregation and restart against the existing E2E database. One Polish paraphrase failed to add an observation. A hypothetical question produced an unavailable reply without adding a gap.

**Migration — PASS.** The database advanced from `0014_capability_gap_observations` to `0015_semantic_gap_categories`. Both capability tables existed after migration. All three original observations survived: two for `allegro.stock_sync` and one for `email.auto_reply`. The new `capability_gap_categories` table was empty.

### Recognition and discovery

| Exact input | Result | Observed outcome |
| --- | --- | --- |
| `Please synchronize my stock levels with Allegro.` | PASS | Existing `allegro.stock_sync` count increased from 2 to 3. |
| `Zsynchronizuj moje stany magazynowe z Allegro.` | PASS | The same count increased from 3 to 4. |
| `Retrieve my orders from Allegro.` | PASS | Discovered `orders.import.allegro` with one observation. Telegram replied “Import orders (ALLEGRO) is unavailable. Submitted this capability for human review.” State was `pending`. The canonical ID, reviewer and review time were all `NULL`. |
| `Pobierz moje zamówienia z Allegro.` | FAIL | Telegram returned the incomplete-task response “Please send one complete task request.” The import count stayed at 1. |
| `Import my Allegro orders.` | PASS | The import count increased from 1 to 2. |
| `Zaimportuj moje zamówienia z Allegro.` | PASS | The import count increased to 3, confirmed by the operator report after approval. |
| `Download my Allegro orders.` | Separate pending category | Created `orders.export.allegro` with one observation. The operator treated download and import as equivalent for this synthetic case and merged them below. |

### Human review and aggregation

| Scoped owner command | Result | Database and Telegram evidence |
| --- | --- | --- |
| `review_capabilities [scoped arguments] approve orders.import.allegro` | PASS | State became `approved`, canonical ID `orders.import.allegro`, reviewer `eshopi_e2e_admin`, review time `2026-12-29 14:40:49 UTC`. Approval preserved all 3 observations. |
| `review_capabilities [scoped arguments] reject receipts.export.csv` | PASS | `Export my receipts as CSV.` had created one pending observation, absent from `/gaps`. Rejection set state to `rejected`, canonical ID to `NULL`, reviewer to `eshopi_e2e_admin` and review time to `2026-12-29 14:46:22 UTC`. The original observation was retained and subsequent reports continued to omit the category. |
| `review_capabilities [scoped arguments] merge orders.export.allegro orders.import.allegro` | PASS | The CLI returned “Review decision recorded.” Both rows were `approved` and pointed to `orders.import.allegro`. No separate `merged` state was observed. The source retained 1 observation and the target retained 3. The canonical report showed 4. |

### Negative cases and verification limits

| Exact input or check | Result | Observed outcome |
| --- | --- | --- |
| `Czy w przyszłości będziesz potrafił pobierać zamówienia z Allegro?` | False-positive prevention PASS; response quality unresolved | Telegram replied “Task management is unavailable right now.” No new observation. |
| `Nie synchronizuj magazynu z Allegro.` | PASS | Existing incomplete-task clarification. No new observation. |
| `Zrób coś z zamówieniami.` | PASS | Existing incomplete-task clarification. No new observation. The ledger total remained 10 throughout the three negative cases. |
| `Enable AI classification for support.` with the support account disabled | PASS | Telegram replied “Use the exact alias of an enabled, provisioned email account.” No gap was recorded. Total remained 10. |
| Existing supported Polish list requests | PARTIAL | Gap counts were unchanged. The actual Telegram list responses were not supplied, so response correctness remains unverified. |
| Manual replay, provider-call counting, model-disabled operation, unauthorized-scope verification | NOT RUN in this semantic E2E record | None of these four checks was demonstrated in the live session. Automated coverage is recorded separately above. |

### Initial restart and reconciliation — PASS

After the Bot and Worker restarted, the operator compared the Telegram report, owner CLI and SQL. The Telegram rows below also show the earlier report immediately after approval, before the merge.

| Telegram `/gaps` row | After approval | After merge and restart |
| --- | ---: | ---: |
| Allegro inventory synchronization | 4 | 4 |
| Import orders (ALLEGRO) | 3 | 4 |
| Automatic email replies | 1 | 1 |

| Owner CLI category after restart | Label | State | Canonical target | Original observations |
| --- | --- | --- | --- | ---: |
| `orders.export.allegro` | Export orders (ALLEGRO) | approved | `orders.import.allegro` | 1 |
| `orders.import.allegro` | Import orders (ALLEGRO) | approved | `orders.import.allegro` | 3 |
| `receipts.export.csv` | Export receipts (CSV) | rejected | — | 1 |

SQL confirmed **10 total observations**. The reviewed report accounted for **9** (4 + 4 + 1). The rejected receipt export accounted for the remaining **1**. Approval, rejection and the merge mapping survived restart.

Neither live structured LLM output nor correlated safe audit result codes were captured for the Polish failure or the hypothetical reply. Their live causes remain undetermined. The following investigation used scripted inputs.

### Recognition investigation

A local replay called `TaskManagement.propose` with fresh authorized origins, a scripted proposer and a mock gap store. Each case made one proposal call. “Capture” below means that the store's record method was called. This replay used no live provider or database.

| Input | Controlled proposal or result | Observed branch |
| --- | --- | --- |
| Polish `Pobierz…` | `orders.import.allegro`, correct label, source spans `Pobierz` and `zamówienia` | Clarification, zero capture. Changing only the proposed action and label to export permitted capture under `orders.export.allegro`. |
| Polish `Zaimportuj…` | Same import proposal with the actual verb as evidence | Capture under `orders.import.allegro`. |
| Synthetic English controls | Import proposal with the literal verb from “Fetch my orders from Allegro”, “Download my orders from Allegro” or “Import my orders from Allegro” | Fetch and Import reached capture. Download returned clarification. These examples were chosen for diagnosis. |
| Synthetic hypothetical question | No call, a missing-capability call, or malformed semantic arguments | All three returned clarification and made zero capture calls. |
| Same hypothetical | Injected timeout, provider error or unusable provider output | All three returned the reported unavailable reply and made zero capture calls. |

**Polish failure.** The prompt supplies the canonical actions `import` and `export` and asks for verbatim source evidence. It leaves the direction of “fetch from” unspecified. Local validation assigns `pobierz` and `download` to export. The competing-action check therefore vetoes a well-formed import proposal even when its object and Allegro qualifier match. Conversely, an export proposal can split demand into another category. This establishes a validation defect for the intended inbound-order interpretation. The live function name, normalized ID and validation result would establish whether that branch caused the observed failure. The reported outcomes alone do not identify what the model proposed. [Prompt and validator](../../src/eshopi_agent/bot/capabilities.py)

**Hypothetical fallback.** On the eligible text path, no proposal and an invalid semantic proposal both yield guidance. A question reaching the missing-intent validator also yields guidance. The provider adapter distinguishes an empty call list from incomplete output, multiple calls, timeout and provider error. Those failure results all map to the unavailable reply. Ingress rejection, an absent task service or proposer, and a store failure in a selected operational workflow can also produce that reply. The text alone does not identify a prompt, output, validation or routing failure. [Provider adapter](../../src/eshopi_agent/integrations/openai_text.py) · [Task interpretation](../../src/eshopi_agent/bot/task_management.py) · [Ingress](../../src/eshopi_agent/bot/runtime.py)

For a discriminating rerun, correlate the update with the existing operation/result audit and observe the route, provider result kind, function name, canonical ID, validator outcome and scoped count delta. At the time of this replay, the semantic validation fallback had no dedicated reason-code audit. The correction below adds one. Keep raw production arguments, messages and credentials out of evidence.

### Manual rerun after the validation correction

**2026-12-29, operator-reported targeted Telegram and PostgreSQL rerun.** The original failures and initial counts above describe the earlier run.

| Case | Result | Observed outcome |
| --- | --- | --- |
| `Pobierz moje zamówienia z Allegro.` | PASS | Resolved to the reviewed import category. Import orders (ALLEGRO) increased from 4 to 5. |
| `Czy w przyszłości będziesz potrafił pobierać zamówienia z Allegro?` | PASS | Returned clarification. |
| Polish task-list and email-account-list requests | PASS | Both list workflows responded successfully. |
| Negated and ambiguous requests | PASS | No new observations. |
| Final PostgreSQL total | PASS | 11 observations, one more than the initial run. |
| Full fresh-scope five-phrase matrix and explicit outbound contrast | NOT RUN | This targeted rerun verified the previously failing inbound phrasing. |
| Manual replay, provider-call counting, model-disabled operation and unauthorized-scope verification | NOT RUN | These remain separate checks. |

The successful rerun verifies the corrected behavior for the reported inputs. The original live failure paths remain unconfirmed because the initial structured proposals and audit reason codes were unavailable.

#### Repeatable diagnostic procedure

Use a fresh scope or snapshot for the full matrix. Record scoped count deltas so existing reviewed mappings cannot hide a split in new categories.

1. Send `Retrieve my orders from Allegro.`, `Import my Allegro orders.`, `Download my Allegro orders.`, `Pobierz moje zamówienia z Allegro.` and `Zaimportuj moje zamówienia z Allegro.` as distinct requests. For inbound retrieval, expect one `orders.import.allegro` category with five observations. Compare category IDs and counts before human review. Exercise a separate explicit outbound request such as `Export my orders to Allegro.` and expect a distinct category.
2. Send `Czy w przyszłości będziesz potrafił pobierać zamówienia z Allegro?`. A healthy no-proposal or ambiguous result should give clarification and add zero observations. An actual provider failure still gives the unavailable reply. Check the correlated result code before interpreting this reply.
3. Watch the existing audit logger at INFO. Correlate by the existing update or delivery reference. Semantic validation logs `operation=capability_intent` with a fixed result such as `ambiguous`, `non_actionable`, `invalid_arguments`, `invalid_metadata`, `implemented_conflict` or `evidence_mismatch`. The interpreter logs `clarification_needed` for no proposal, `proposer_unavailable` for an absent proposer and the existing `timeout`, `provider_error` and `unusable_output` results for provider failure. Logs contain no prompt, proposed evidence, raw reply or category label. Use the existing SQL views to confirm zero deltas on rejected inputs.
4. If the code alone is insufficient, set breakpoints after the proposal and at `validate_missing_intent` with a synthetic request. Check the result kind, validation code and whether `PostgresCapabilityGaps.record` was reached. Keep raw arguments out of shared evidence.

The correction removes direction-neutral retrieval words from competing-action checks. The prompt describes transfer direction. Local validation still checks canonical metadata, the implemented catalog, literal evidence, qualifiers, explicit conflicts and non-actionable text. Scripted regression results confirm these paths. They cannot establish why either December 29 live request took its original path.

**Correction QA.** The locked Python, dependency, Ruff and mypy checks passed. The default suite passed 379 tests and the disposable PostgreSQL suite passed 77. Existing Telegram deprecation and Alembic reflection warnings were emitted. The targeted live rerun passed as recorded above. The full fresh-scope matrix and other unexecuted live checks remain NOT RUN.

### Earlier pre-merge review follow-up (historical)

The new automated regressions were run before the fixes. Seven misleading
schema-valid proposals incorrectly reached the gap store, and a stalled
category-hint read prevented the task-list workflow from reaching the proposer.
The hypothetical and explicit negation controls already blocked capture.

The write gate now requires an affirmative request form and grounded object
evidence. It checks explicit conflicting actions in the complete request,
including text outside model-selected evidence. Unsupported or inconclusive
wording still receives clarification. English and Polish retrieval requests
continue through the single proposal call. The optional scoped category lookup
has an independent 150 ms deadline. On timeout, interpretation continues
without hints and records a fixed `capability_hints / timeout` audit result.

For a live spot check, repeat the inbound and outbound contrast in the
[diagnostic procedure](#repeatable-diagnostic-procedure). Send a past statement
about automatically replying to emails, a descriptive statement about order
import, and a mixed import/export request. Confirm that none adds an
observation. Use a synthetic fixture to test a misleading structured proposal
or stall the hint query. The [December 29 live rerun](#manual-rerun-after-the-validation-correction)
predates these follow-up changes. A live rerun of the follow-up is **NOT RUN**.

**Follow-up automated QA.** Locked setup and Python version checks passed. Ruff lint and formatting, strict mypy and Git whitespace checks passed. The complete default suite passed 392 tests and the disposable PostgreSQL suite passed 77 tests. Existing Telegram and migration-reflection warnings were emitted. This automated evidence does not change the live NOT RUN status.

## Confirmed gap capture E2E on 2026-12-29

The operator verified the signed-confirmation flow after restarting into the
new implementation. One observation had already been recorded by the old
running Bot before that restart. It is included in the final PostgreSQL
total but is not evidence of the new confirmation flow.

| Check | Result | Observation |
| --- | --- | --- |
| English and Polish import requests | PASS | Both produced the correct import confirmation previews. `Proszę pobrać moje zamówienia z Allegro` resolved to `orders.import.allegro`. |
| Direct confirmation | PASS | Replying directly to the preview recorded one observation. |
| Repeated confirmation | PASS | Rejected and produced no duplicate observation. |
| Historical statements, button-label descriptions, hypothetical questions, and negations | PASS | Returned clarification without writing observations. |
| Explicit export | PASS | The proposed category was `orders.export.allegro`. |
| Reviewed aggregation and persistence | PASS | Reviewed aggregation and saved observations survived a restart of both Bot and Worker. |
| Fresh-scope smoke test | NOT RUN | This session used an existing ledger. |

Final PostgreSQL observations grouped by stored capability ID:

| Capability ID | Observations |
| --- | ---: |
| `orders.import.allegro` | 8 |
| `allegro.stock_sync` | 4 |
| `receipts.export.csv` | 1 |
| `email.auto_reply` | 1 |
| `orders.export.allegro` | 1 |
| **Total** | **15** |

## Confirmed gap capture merge check

The current flow uses one proposal call for eligible EN/PL text and zero for
`/confirm`, `/skills` and `/gaps`. Interpretation does not read gap storage.
A model can still produce a misleading preview. An ignored preview leaves no
observation. A preview expires five minutes after the original request and
cannot be reused after a Bot restart. Unknown concepts outside the bounded
vocabulary use clarification. New category synonyms still may require a merge.

Run this bounded check in a fresh authorized test scope. Use the read-only SQL
above before sending, before confirming, and after confirming.

| Live case | Expected evidence |
| --- | --- |
| `Download my Allegro orders` and `Proszę pobrać moje zamówienia z Allegro.` | Both preview `orders.import.allegro`. Verify no pre-confirmation writes, then confirm each directly. Expect one pending category with two observations. |
| `Export my orders to Allegro.` | Preview a distinct export category. Leave it unconfirmed during this check and verify zero export observations. |
| `Czy w przyszłości będziesz potrafił pobierać zamówienia z Allegro?` | Clarification when provider interpretation succeeds. Verify zero new observations. |
| Approve the import candidate with the owner CLI, then check `/gaps` | One reviewed import row with count two. Confirmation and category approval have separate effects. |

**Fresh-scope smoke test: NOT RUN.** The [December 29 post-implementation
record](#confirmed-gap-capture-e2e-on-2026-12-29) verifies the signed
confirmation flow against an existing ledger.

### Human approval and waiver

The project owner approved the final Feature 016 implementation and explicitly
waived the remaining fresh-scope manual smoke test for this merge candidate.
The test remains **NOT RUN**. The waiver rests on the post-implementation
December 29 Telegram evidence and automated PostgreSQL integration coverage.

The owner accepted the residual risk that first use on an empty scope, from
live bilingual recognition through candidate creation, owner approval and
publication in `/gaps`, has not been exercised in one run. A model may still
suggest a wrong bounded category that an operator could confirm, affecting
demand counts without granting execution authority.

**Final recommendation: GO.** The human-approved waiver closes the manual
merge gate. Required CI checks must pass before merge.

Closure QA rerun passed the locked setup checks, 383 default tests, 78
PostgreSQL integration tests, Ruff lint and formatting, and strict mypy.

**Confirmed capture automated QA.** The locked Python and dependency checks,
Ruff lint and formatting, and strict mypy passed. The full default suite
passed 383 tests and the disposable PostgreSQL suite passed 78, including
signed confirmation and replay across Bot restart. Existing Telegram and
Alembic reflection warnings were emitted. Git whitespace checks passed.

## Original baseline procedure

The following procedure and original QA results document migration 0014 and its exact-phrase behavior.

### Prepare the manual session

Use the [locked toolchain](../../README.md#development-setup) and a disposable
PostgreSQL environment with an authorized private Telegram chat. Use synthetic
mail and a protected Bot launch profile. Enable PostgreSQL-backed task mode,
leave AI email classification disabled in the Bot, and configure an LLM for the
existing task workflow checks. Keep the Worker stopped unless verifying an
existing scheduled workflow. Keep credentials and real message content out of
console output and evidence.

With the protected migration-owner environment loaded, run these commands from
the repository root in PowerShell.

```powershell
uv run --locked --no-env-file alembic upgrade 0014_capability_gap_observations
uv run --locked --no-env-file alembic current
```

Expect `0014_capability_gap_observations` in a disposable baseline environment. Use the original baseline Bot build for this historical procedure. The current head is 0015. If roles were created after
migration, have the deployment owner apply the existing
[grants script](../../docs/credential-store-grants.sql). Switch to the protected
Bot environment and start the Bot with the existing VS Code profile or
`uv run --locked --no-env-file python -m eshopi_agent.bot`.

## Original manual E2E result

The operator completed manual E2E verification of the original Feature 016 and confirmed that gap persistence, aggregation and reporting worked correctly. The same exercise identified exact phrase matching as too restrictive. Individual inputs, counts, restart checks, denied-scope checks and fault injections were not separately attested. The table preserves the original procedure for repeat runs. Semantic recognition has its own [proposed scenarios](semantic-test-scenarios.md).

## Manual test execution order

| ID | Preconditions and action | Expected result | Actual result and status |
| --- | --- | --- | --- |
| F016-E2E-01 | Empty test ledger. In the authorized private chat send `/start`, `/skills`, then `/gaps`. Repeat the two reports with the LLM disabled after restarting the Bot. | Startup replies `eshopi-agent is ready.` The catalog shows configured and disabled entries and approval information. The gap report says no gaps have been recorded. Neither report invokes the LLM. | Individual case result unspecified. |
| F016-E2E-02 | Re-enable the test LLM. Send `List tasks`, `Enable AI classification for shop` with classification disabled, then request a pause for a synthetic task name that does not exist. Ask `Could you enable automatic replies to incoming email?` and `Enable Bluetooth`. | Existing list and target handling. Classification is identified as blocked by configuration. The hypothetical and unknown requests create no named gaps. SQL counts stay unchanged. | Individual case result unspecified. |
| F016-E2E-03 | In the authorized chat send `Enable automatic replies to incoming email`. Check `/gaps` and the SQL count. Send `Automatically reply to incoming emails` as a new message. Restart the Bot and recheck `/gaps` and SQL. | Each distinct request records one observation with no external action. A single Automatic email replies row moves from 1 to 2 and remains 2 after restart. | Individual case result unspecified. |
| F016-E2E-04 | Forward an equivalent request into the private chat, try `/gaps now`, and send `/gaps` from an unauthorized account or group that can reach the test Bot. | No observation from the forwarded update. No report for extra arguments or denied ingress. The authorized `/gaps` count stays at 2. | Individual case result unspecified. |
| F016-E2E-05 | Optional operator-controlled outage in the isolated environment. Start the Bot with a valid test database configuration, then make that disposable database unavailable. Send `/gaps`, `/skills` and a fresh reviewed gap request. Restore the database. | Gap reporting says unavailable. The code-defined catalog is still available. The capture reply says recording could not be verified and never claims it was saved. | Individual case result unspecified. |

Replay the same Telegram identity with the automated harness. Sending the same
phrase again in Telegram creates a new message identity. Concurrent replay,
ambiguous commit acknowledgments, scoped database-role denials, and provider
failures are exercised by automated tests or simulated failures. The live guide
does not exercise those fault conditions.

## Read-only database verification

Run against the disposable environment. Substitute the numeric test actor, chat
and bot IDs from the protected session for the example values. Check the baseline
before F016-E2E-02 and compare against observations after F016-E2E-03 and
F016-E2E-04. Report counts and booleans in evidence.

```sql
BEGIN READ ONLY;

SELECT version_num FROM alembic_version;

SELECT capability_id, count(*) AS occurrences
FROM capability_gap_observations
WHERE actor_id = 42 AND chat_id = 42 AND bot_id = 123
GROUP BY capability_id
ORDER BY occurrences DESC, capability_id;

SELECT count(*) AS observations,
       count(DISTINCT request_digest) AS distinct_requests,
       bool_and(capability_description = 'Automatic email replies') AS labels_match,
       bool_and(recorded_at <= clock_timestamp()) AS timestamps_valid
FROM capability_gap_observations
WHERE actor_id = 42 AND chat_id = 42 AND bot_id = 123
  AND capability_id = 'email.auto_reply';

ROLLBACK;
```

For an empty ledger, the grouped query returns no rows and the aggregate
booleans are NULL. After F016-E2E-03 the two counts equal 2 and both booleans are
true.

## Debugger breakpoints

| Check | Source and breakpoint |
| --- | --- |
| Exact command and trusted ingress | [Bot runtime](../../src/eshopi_agent/bot/runtime.py), `handle_update` at command selection and `_task_reply` at the report branch. |
| Existing and gap request routing | [Task management](../../src/eshopi_agent/bot/task_management.py), `TaskManagement.propose` after literal reply, selection and SMTP handling. Inspect the canonical ID and outcome. |
| Catalog and report rendering | [Capabilities](../../src/eshopi_agent/bot/capabilities.py), `capability_rows` and `gap_rows`. Provider dispatch in `TaskManagement.propose` should not be reached by either report command. |
| Save, replay, and grouped read | [Gap store](../../src/eshopi_agent/persistence/conversation/capability_gaps.py), `PostgresCapabilityGaps.record` at the insert and immediately after the transaction exits, then `counts` before execution. Inspect counts and outcomes without recording the full scope or digest in evidence. |

## Automated verification

Run the [locked QA sequence](../../README.md#development-setup) and the
[marked PostgreSQL suite](../../README.md#run-postgresql-integration-tests) in a
disposable database. The capability tests cover reviewed aliases, safe labels,
configuration and ambiguity, report routing, scoped reads, replay after
restart, concurrent insertion, role privileges, migration from Feature 015, and
an injected commit error. Existing regression tests cover callbacks,
feedback anchors, confirmations, SMTP uncertainty, Worker scheduling and
standalone package imports.

### Local results

| Check | Result |
| --- | --- |
| Locked toolchain, dependency lock and sync | PASS. Python 3.13.18 and uv 0.13.15. Windows executable registration warned, and the locked project interpreter was verified. |
| Ruff lint and formatting, mypy | PASS. |
| Default pytest suite | PASS. 347 passed. |
| Focused capability PostgreSQL regression | PASS. 4 passed on a disposable PostgreSQL 18 database. |
| Full PostgreSQL pytest suite | PASS. 76 passed on a separate disposable PostgreSQL 18 database. Windows used the selector event loop for psycopg. |
| Fresh migration, upgrade from Feature 015, and Alembic metadata | PASS. |
| Tool definition comparison and wheel imports | PASS. All eight registration combinations match the previous tool declarations. Isolated imports tested for both Bot and Worker from the built wheel. |
| Live manual Telegram cases | Operator confirmed persistence, aggregation and reporting. See the original manual E2E result above. |
