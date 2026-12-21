# Data Model — Execution Evaluation & Feedback

The additive migration follows `0010_email_recovery`. Keep historical rows intact
and leave new observations null until a supported run measures them. No historical
event backfill, shadow execution table, or new role is required.

## Existing execution evidence

| Canonical field | Constraints and meaning |
| --- | --- |
| `EmailClassification.model_id` | Nullable provider-reported identifier. Accept a nonempty safe identifier of up to 128 ASCII characters in the allowlist `A–Z a–z 0–9 . _ : / -`. Reject settings secrets or values recognized as credentials. Never substitute deployment configuration. |
| `EmailClassification.model_duration_ms` | Nullable nonnegative elapsed milliseconds for the latest settled classification attempt's bounded model call. Clear both observations when a counted attempt settles without a model call or expires after an interruption. Preserve the previous observation when a pre-call deferral rolls back the attempt count. |
| `ReplyOperation.model_id` | Same nullable safe identifier as classification. Applies to draft and regenerate only. A no-call failure or discovery leaves it null. |
| `ReplyOperation.model_duration_ms` | Nullable nonnegative elapsed milliseconds for the bounded draft or regenerate model call. Timing excludes queue, IMAP preparation, and retry wait. Recovery without a measured stop cannot supply a duration. |

Model identity and elapsed time are independent. A call may have measured
duration when a provider exception supplies no model identifier. Write available
facts only under the existing valid claim. Preserve current status, safe
reason, attempt count or intent, and readiness as the authoritative facts.
Classification's existing attempt count is not a provider-call count and reply
generation has no new retry counter.

## Draft result and explicit feedback

The canonical result is the existing draft ID and exact revision. An originating
operation can be resolved when its recorded output identifies that same version.
The draft's immutable owner and scope remain the source of feedback attribution.
A Telegram view binds an interaction to the result. It can expire independently
of the durable evidence.

| Canonical field | Constraints and meaning |
| --- | --- |
| `DraftFeedback.draft_id` | Required foreign key to the existing draft. Together with `draft_revision`, forms the unique rating key. The referenced draft supplies actor, bot, and chat scope. |
| `DraftFeedback.draft_revision` | Required positive integer. Copy the exact open revision only after the scoped target is revalidated and locked. Later revision changes do not rewrite history. |
| `DraftFeedback.rating` | Required `positive` or `negative`. First committed rating wins. |
| `DraftFeedback.reason` | Nullable. Negative feedback only. One of `factual_issue`, `missing_context`, or `tone_or_wording`. Mutually exclusive with a comment. |
| `DraftFeedback.comment` | Nullable. Negative feedback only. Trimmed plain text of 1–400 characters, subject to safe-input checks. Purge on supersession, discard, outbound handoff, or draft expiry. A scrubbed comment leaves the rating intact. |
| `DraftFeedback.created_at` | Required database acceptance time. Redisplay or replay does not update it. |

Check scope and current grants using existing locks before the insert and check
the bound view and revision again before committing. Use a single uniqueness
conflict path to return a safe already-recorded acknowledgement. Unsafe text
stays out of persistent context, ratings, logs, receipts, and model inputs.

The Bot needs insert, a minimal key projection, and targeted comment cleanup.
Allow the Worker to clear comments by key during draft replacement or expiry,
with no permission to read text. Public and the credential-operator role receive
no access. Keep the existing classification and provider credentials isolated.

## Behavioral signals

| Signal | Canonical evidence |
| --- | --- |
| Revise | Accepted `regenerate` operation ID and receipt, its existing `draft_id`, input `draft_revision`, and creation time. Subsequent generation settlement is a separate outcome. |
| Discard | Existing committed `discarded` state, draft ID, immutable final revision, and state-change timestamp. |
| Confirmed Send | Existing outbound job ID and receipt, `reply_draft_id`, job creation time, and the revision sealed by confirmation. SMTP status is separate. |

These are separate evidence types projected from committed state. Verify that
queued and discarded draft revisions cannot change. Retain safe metadata under
the existing audit boundary and follow the existing content cleanup paths.
