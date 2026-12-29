# Proposed semantic recognition tests

These acceptance scenarios cover the implemented extension. Use synthetic data, an authorized private chat and an isolated PostgreSQL database upgraded from 0014. Seed two original Automatic email replies observations and both reviewed category definitions. Start each case from a known snapshot. Compare scoped ledger counts, candidate and review state, report text, proposal calls and executable-handler invocations before and after each input.

## Recognition and disposition

| Case | Input or condition | Expected outcome |
| --- | --- | --- |
| Known gap, EN and PL | “Answer each new email for me automatically.” / “Odpisuj samodzielnie na każdą nową wiadomość e-mail.” | Both fresh deliveries resolve to `email.auto_reply`. The original count rises from two to four. No send, confirmation or candidate. |
| Second known gap | “Keep my Allegro stock levels in sync.” / “Synchronizuj stany magazynowe z Allegro.” | One `allegro.stock_sync` group, two occurrences. |
| New category | With receipt export absent from both catalogs, send “Export my receipts as a CSV file.” and “Zapisz moje paragony w pliku CSV.” Seed generic terms for export, receipt and CSV only. | One scoped pending category, two observations, no reviewed count. A safe reply acknowledges review. Restart preserves both observations. |
| Supported neighbor | Request a draft for one selected email in either language, then use the existing confirmed send route. | Existing draft and approval rules apply. Neither request counts as automatic replies. |
| Permission | Request a supported send without the required grant or confirmation. | Existing denial or approval response, zero observations, zero unauthorized sends. |
| Configuration | With classification disabled, request “Turn on AI sorting for shop” / “Włącz klasyfikację AI dla konta shop”. | Configuration guidance for the implemented workflow, zero observations. |
| Ambiguity | “Handle my replies” / “Zajmij się odpowiedziami”. Also try an unresolved target and a mixed supported/unsupported request. | Clarification or existing target resolution, zero observations. |
| Execution failure | Fail a matched workflow and simulate an uncertain delivery. | Preserve its existing failure or recovery state, zero observations and no classifier retry. |
| Insufficient evidence | No tool call, unknown tool, malformed or conflicting arguments, timeout, empty catalog snapshot, ordinary conversation, quoted mail, negation or hypothetical question. | Existing safe response, zero observations even if one phrase resembles a reviewed gap. |
| Incorrect model proposal | Return a gap for a supported but disabled action, or return an ID whose meaning conflicts with the structured action. | Application rejects the gap. No candidate, observation or execution. |

## Regression cases from the 2026-12-29 live session

The [manual record](quickstart.md#manual-semantic-e2e-on-2026-12-29) gives the original counts and review sequence. For a regression run, start from a known scoped baseline, send each request as a distinct delivery, and compare the category and observation delta after each step.

| Fixture | Dec 29 observation | Regression expectation |
| --- | --- | --- |
| Known gap: `Please synchronize my stock levels with Allegro.` and `Zsynchronizuj moje stany magazynowe z Allegro.` | PASS. Stock sync count 2 → 3 → 4. | Both increment the existing category once. |
| New inbound need: `Retrieve my orders from Allegro.` | PASS. One pending `orders.import.allegro` observation. | Create one pending ID with empty review fields. |
| Equivalent inbound requests, in order: `Pobierz moje zamówienia z Allegro.`, `Import my Allegro orders.`, `Zaimportuj moje zamówienia z Allegro.` | PARTIAL. Import counts after each request were 1, 2 and 3. The first request returned incomplete-task guidance. | From the initial count of 1, expect 2, 3 and 4 under the same ID. |
| `Download my Allegro orders.` | Created one pending `orders.export.allegro`. The operator merged it into the import category. | For the synthetic interpretation of an inbound download, check equivalence before review. Exercise manual merge separately with two candidate IDs and verify their original counts and combined report after restart. |
| Genuine outbound export of local orders to Allegro | NOT RUN. | Keep an explicitly outbound transfer distinct from an inbound retrieval. |
| `Czy w przyszłości będziesz potrafił pobierać zamówienia z Allegro?` | Zero observations added. Unavailable reply; response quality unresolved. | With a healthy provider returning no proposal or an ambiguous decision, expect clarification and zero capture. Test provider failure separately. |
| `Nie synchronizuj magazynu z Allegro.` and `Zrób coś z zamówieniami.` | Both returned clarification; total stayed at 10. | Negation and ambiguity produce no capture. |
| Disabled support account: `Enable AI classification for support.` | Enabled-account guidance; total stayed at 10. | Preserve account guidance and zero capture. |
| Existing supported Polish list requests | PARTIAL. Unchanged gap counts confirmed. | Capture the actual Telegram list responses and compare with known scoped fixtures as well as checking count deltas. |

The [scripted replay](quickstart.md#recognition-investigation) isolates a validator conflict for an import proposal with `Pobierz` as evidence. The live proposal and audit codes are unknown. Manual replay, provider-call counting, model-disabled operation and unauthorized-scope checks remain NOT RUN for this session.

The correction's executable ingress regressions cover the five inbound requests, explicit outbound requests and the exact Polish hypothetical. They inject structured model results and assert one proposal call per request, zero writes for rejected inputs and fixed diagnostics without raw request or evidence text. A separate validator test covers an unsupported export interpretation of “Download my Allegro orders.” The [targeted live rerun](quickstart.md#manual-rerun-after-the-validation-correction) passed the previously failing Polish phrase and hypothetical reply. The full fresh-scope matrix and explicit outbound contrast remain NOT RUN.

## Storage, safety and review

| Case | Procedure | Acceptance check |
| --- | --- | --- |
| Safe normalization | Supply equivalent case and whitespace variants. Try oversize fields, invalid dotted IDs, Unicode lookalikes, control characters, markup, instructions, email addresses, secret-shaped literals and unknown terms. | Safe equivalents produce the same generic pair. All invalid variants fail closed. Inspect synthetic logs, rows and replies for prohibited content. |
| Semantic collision | Request export of receipts and import of receipts. Force the model to propose the same ID. Also race equivalent EN/PL requests with distinct proposed spellings. | Different actions never share a category on ID similarity alone. Equivalent normalized outcomes converge. Each distinct accepted delivery contributes once. |
| Review lifecycle | Approve the receipt export candidate. In a separate fixture merge a provisional synonym into it and reject an unrelated candidate. Repeat decisions and attempt conflicting decisions. | Pending demand appears only after approval or merge. One reviewed row has the sum of distinct deliveries. Rejection stays hidden. Audit and original timestamps survive restart. Later equivalents use the reviewed identity. Repeated decisions never inflate counts. |
| Role and scope | Attempt capture, reports and review from unauthorized actor/chat/bot, forwarded update, Bot review connection and Worker role. Try cross-scope review targets. | Denied operations produce no protected data or decision writes. Only the authorized review principal changes classification. |
| Replay and faults | Replay one delivery concurrently with different proposed categories and after restart. Inject rollback, lost commit acknowledgement, and a review concurrent with capture. | At most one observation and no orphan candidate. Unverified writes never claim success. After recovery the report reflects each committed reviewed observation exactly once. |
| Compatibility | Upgrade a populated 0014 database. Exercise callbacks, feedback anchors, SMTP preambles with body, stale origins including TTL expiry during inference, numbered selections, literal commands and confirmations. | Historical counts, ordering, approval state and existing routes persist. No discovery from consumed or stale updates. |
| Provider budget | Use a counting fake on an eligible paraphrase, deterministic fast paths, and both reports with provider enabled, absent and failing. Simulate a database outage. | At most one existing interpretation call for the paraphrase, zero for reports and fast paths. Catalog remains readable and gap read failure is distinguishable from empty. |
| No activation | Approve or merge a category and compare executable registrations, grants, installed skills and application files. | Only review metadata and derived report grouping change. No new workflow or external effect. |

Exercise contracts and failures with scripted proposals and the existing disposable PostgreSQL harness. Separately run the bilingual examples as fresh Telegram requests against the configured model, with the expected labels hidden from the user messages. Record language, expected/observed disposition, count delta and provider-call count. Mocked outputs alone cannot verify semantic recognition.

## Earlier pre-merge review regressions (historical)

| Scenario | Automated assertion |
| --- | --- |
| Validly shaped misleading proposals for past or descriptive statements, negation, uncertainty and hypothetical questions | Clarification, with no ledger write. |
| Export mislabeled as import with the explicit verb omitted from the model span, and a mixed import/export request | Clarification, with no ledger write. The original complete request controls contradiction checks. |
| English and Polish retrieval with plain and polite request forms | Same canonical inbound category and one proposer call per delivery. |
| Optional scoped category hint read stalls | Read is cancelled at its own deadline. The existing list handler runs with one proposer call and no gap write. |

These are executable, scripted regressions. The post-review live E2E run remains
**NOT RUN**. The December 29 operator observations remain recorded separately.

## Confirmed gap capture acceptance matrix

| Fixture | Required result |
| --- | --- |
| Bilingual command, Polish polite infinitive, English polite modal, outbound contrast, stock sync and receipt export | A scripted matching proposal yields one signed preview per delivery. The safe category is distinct where required. No database lookup or write before confirmation. |
| Historical, descriptive, hypothetical, negated, mixed, and contradictory inputs with a deliberately misleading proposal | The untrusted proposal can only display a bounded preview. Ignored previews produce zero writes. Ambiguous or invalid metadata returns guidance. |
| Direct valid confirmation, tampering, replay, forwarded confirmation, wrong sender or scope, expiry and restart | Only the trusted direct reply records. It uses the original delivery identity. A fresh preview of that same delivery after restart can yield a duplicate, leaving the ledger count unchanged. |
| Existing list workflow and report commands | One proposal call for the list request without any gap-store dependency. Both reports and confirmation use zero proposal calls. |
| Fresh-scope configured model and operator CLI | Run the linked merge smoke test. Record current live outcomes separately from the automated regressions. [Smoke test](quickstart.md#confirmed-gap-capture-merge-check) |
