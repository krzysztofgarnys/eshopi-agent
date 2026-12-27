# Data Model: Prompt Improvement Agent

## Improvement request

Add one deployment-owner-only PostgreSQL table. Use existing prompt, activation, and evaluation foreign keys where applicable. Keep application roles and PUBLIC outside the table's grants.

| Field | Meaning |
| --- | --- |
| Request UUID, actor, capability, operation | Generated correlation ID, verified database owner, selected capability, and fixed improvement operation. |
| Started and finished at | Database timestamps. An unfinished record has no finish time. |
| Baseline version and activation | Captured together from the active selection for the capability. Nullable before a successful capture. Keep the activation identity even if the same version is restored later. |
| Candidate version | Optional unique link to a single immutable prompt version of the same capability. Register and attach in one owner transaction. |
| Baseline and candidate run UUIDs | Optional links to existing Feature 014 evaluation records. Store each as its run begins in the same transaction. Both refer to the approved evaluation pair when populated. |
| Stage, terminal outcome, safe reason code | Distinguish an in-progress request, completed recommendation, insufficient evidence, rejected proposal, inconclusive comparison, and failure. Store only fixed codes. |

The initial owner-authorized record is persisted before evidence access or provider calls. State advances from baseline capture and evidence selection to candidate registration, paired evaluation, and finalization. Each stage can end the request. Finalization checks the request identity and current stage. Requests cannot claim another request's candidate or reports. Once terminal, a request does not resume or produce another candidate. A hard interruption can leave an unfinished record and a Feature 014 run in progress. That pair is ineligible, and neither record is treated as complete based on elapsed time. The CLI shows a safe correlation ID for failures when available. Pre-authorization denials emit only a structured local denial event, without a database write by the denied principal or disclosure of evidence.

When explicitly activating an improvement candidate, load its association in the existing Feature 014 capability lock. Require a finalized comparable pair, the exact linked run IDs, and the same activation ID originally captured. Apply Feature 014's existing version, definition, safety, and transition checks. A failed or interrupted finalization leaves the candidate inactive and ineligible. A later restore uses the existing explicit restoration rule.

## Evidence projection

Evidence stays in memory. Persist no production row identifiers, ratings, reason counts, raw provider output, or free text in the improvement audit. Reuse Feature 014's safe report rows and packaged synthetic case IDs.

| Source | Selection and validation |
| --- | --- |
| Reply rating | Explicitly project rating, predefined reason, creation time, and temporary keys for exact attribution. Match `DraftFeedbackRow` by draft ID and rated revision to `ReplyOperationRow.draft_id` and `result_draft_revision`. Require the actual AI producer, completed dispatch and pinned baseline version, and matching scope and grants. An initial producer publishes revision 1 with matching draft creation and operation settlement time. A regeneration producer publishes the revision after its input revision. A later operation merely reusing an existing draft is excluded. Fail closed if attribution is missing or ambiguous. A missing predefined reason counts as unknown. |
| Reply retention | Use the same bounded selection of structured ratings still retained under Feature 013's audit rules, including eligible historical revisions. Draft state, draft-content expiry, Telegram view expiry, and the draft's current revision do not gate retained rating metadata. The query reads no comment column, draft or outbound payload, source email, or rendered production request or response. It queries no backup and performs no recovery or backfill. |
| Reply authorization | Require the selected reply AI grant to be the original grant on the draft and producer and still active. Reuse the existing source and grant checks for actor, bot, private chat, mailbox, enabled account and account generation, task and original monitor grant, and UIDVALIDITY. A replacement grant does not authorize history from the prior grant. Check metadata presence, attribution, and permission before use and again before surfacing feedback-derived findings, with no transaction held across a provider call. |
| Evaluation failure | Select scored case or criterion failures from complete, verified Feature 014 reports for the exact baseline prompt under compatible checks and model settings. Provider failures or missing verdicts contribute evidence gaps. |
| Projection sent for proposal | Baseline instructions, capability, counts by predefined negative reason including unknown, stable synthetic case identifiers, and fixed failed-check categories. Use a fixed vocabulary for gaps. |

The request publishes a safe result with its observed coverage, comparison evidence, and recommendation. Production content, credentials, grant identifiers, and source row keys stay out of both model input and the recommendation. Revalidate contributing ratings before registering a proposal and before publishing the recommendation. If a contributing rating is removed or becomes unauthorized, omit the affected feedback aggregates and mark the request inconclusive. Skip registration if it has yet to occur. Any registered candidate stays inactive and ineligible. The audit keeps only safe outcome codes and the existing prompt and evaluation references. Feature 015 adds no copies or retention extensions for feedback.

## Reviewed feedback theme associations

`Dataset.feedback_theme_cases` is an optional tuple of unique `(reason_code, case_id)` pairs on the packaged reply dataset. Each reason code is a predefined Feature 013 negative reason (`factual_issue`, `missing_context`, or `tone_or_wording`). Each case ID must exist in the same revision. An authorized human reviews each pair alongside its synthetic case and independently reviewed expected outcomes before publication. Reject invalid codes, duplicate pairs, out-of-revision case IDs, and associations on classification datasets.

Canonical revision content includes the pairs when present. Publishing or editing associations requires a new revision. Unpopulated associations use the existing canonical representation, preserving the identities of existing definitions and reports. The mapping holds only reason codes and synthetic case IDs.

`Recommendation.uncovered_feedback_themes` contains the distinct, sorted, observed and still-authorized predefined reason codes that have no pair in the selected verified revision. Compute it from the reviewed pairs independently of the prompt verdicts. A missing predefined reason remains an unknown-cause evidence gap. When the selected revision cannot be verified, report that coverage is unavailable. This field is a safe report projection under the existing authorization checks.
