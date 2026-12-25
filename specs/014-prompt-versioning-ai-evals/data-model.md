# Data Model: Prompt Versioning & AI Evals

## Production prompts and execution evidence

| Record | Fields and rules |
| --- | --- |
| `email_prompt_versions` | Immutable ID, capability (`classification` or `reply`), version label unique within the capability, bounded instruction text, creation time, and administrative actor for registered candidates. The migration seeds `baseline-v1` for each capability. Hard-code the original text in the migration so a later adapter change cannot alter an old seed. |
| `email_classifications.prompt_version_id` | Nullable reference to a classification version, on the existing Feature 013 execution row. Write the pin in the existing submit transaction before the provider call. Keep it through deferral, retry, and recovery. Existing model, duration, and attempt observations keep their current semantics. |
| `email_reply_operations.prompt_version_id` | Nullable reference to a reply version, on the existing Feature 013 execution row. Write it with `model_dispatched_at` on current draft and regenerate claims. Discovery never pins. A later safety denial may leave a selection without an actual call, and a dispatched interrupted operation follows the current no-replay rule. |
| `email_prompt_activations` | Increasing activation ID, capability, previous and selected version IDs, action (`seed`, `activate`, or `restore`), authenticated actor, `transition_recorded_at`, and baseline/candidate run IDs for activation. The latest committed entry for each capability is active. The seed has no predecessor. |

Use foreign keys with deletion restricted for referenced versions and validate
capability at each binding or transition. Existing rows stay null and new nulls
mean no known selection. A selection proves the intended instructions, while
existing outcome evidence determines what is known about the provider call.
Feature 013 rating, exact revision, and action records are unchanged.

Expose only the active version ID by capability through a read-only projection of
activation history. The Worker reads this projection and the version instructions.
Grant its reply-row update on the new pin column alongside the existing column
permissions. Classification already has table-level update. Keep new tables and
the projection inaccessible to PUBLIC, with no prompt-specific grants to the Bot or
mailbox credential operator. Ordinary application roles cannot register, activate,
restore, or write evaluation evidence.

Activation reads the current entry after acquiring a row lock on the stable
`baseline-v1` version for the capability. In that transaction, validate the
expected active entry ID, both immutable reports against the verified packaged
definitions and the current baseline, and candidate deterministic safety results.
Append exactly one entry and commit. The non-null `transition_recorded_at` is a
PostgreSQL timestamp with time zone set by `clock_timestamp()` when the database
inserts the audit row after validation. It records transition time within the
successful transaction. A rollback leaves no audit entry. Restoration uses
the same lock and expected active entry and requires the target to appear in
the capability's history. A
same-target request is a no-op, and an old request cannot succeed after the
baseline changes away and back. The migration seeds both initial entries.

## Evaluation definitions and runs

| Record | Fields and rules |
| --- | --- |
| Packaged dataset revision | Capability, SHA-256 revision ID, stable unique case IDs, deterministic check definitions and revision, safety-case designations, bounded synthetic inputs, and expected outcomes. Judged cases also carry verified reference facts, required answer points, and relevant missing facts. Validate the entire dataset and required safety coverage before any model call. |
| Packaged judge prompt | Separate immutable SHA-256 revision of reply-quality instructions and fixed three-criterion rubric. A prompt or rubric edit produces a new revision. |
| `email_prompt_evaluation_runs` | Run ID, authenticated actor, capability, tested prompt version, `dataset_revision_id`, check revision, configured generation model and judge model where applicable, nullable `judge_prompt_revision_id`, safe observed model IDs by stage, timestamps, state, and bounded structured case results. Store the verified dataset identity for each run and the verified judge prompt identity for reply runs only. A run starts as `running`, then finalizes once to `complete` or `incomplete`. An interrupted `running` row is ineligible and can be inspected without resuming it. |
| Case result | Case ID, typed outcome, deterministic safety and other check results, all three quality verdicts where required, and bounded reason codes. Distinguish deterministic-only cases, cases skipped after a deterministic failure, and unevaluated cases. Record known provider model IDs by case/stage when available so mismatches can be detected. |

### Content identities

Represent each declared revision as `sha256:` followed by 64 lowercase hex
digits. Hash the validated definition serialized as UTF-8 JSON with sorted
object keys, compact separators, literal Unicode, and non-finite numbers
rejected. Preserve array order and exact text. Exclude the declared revision
ID from its own hash. The dataset payload includes capability, all reviewed
cases and their context, safety designations, expectations, check definitions,
and the check revision. The judge payload includes the instructions and the
rubric. A change to check logic requires a new check revision.

Recompute and verify the declared hashes before the first provider call and
use those verified definitions for the whole run. Reject invalid or mismatched
definitions before dispatch. Compare runs by stored verified identities and
require matching identities, with the judge identity required for reply runs.
Activation also resolves the referenced definitions from the package and
reverifies their hashes and case coverage in the guarded decision. Missing
definitions or mismatches block activation. Existing reports retain their
original identities.

Persist report metadata and case results together at finalization. Successful
completion requires one settled result for every manifest case. A provider or
runner failure or a missing required verdict leaves the affected cases unevaluated
and blocks activation. A classified miss, invalid generation output scored under
the case expectation, or a judge quality failure can still be a settled result.
Store no raw generated replies, raw judge results, production content, credentials,
or provider exception text. Full request payloads exist only in the invocation.

A comparison reads two runs and computes counts and case-level changes. It has no
separate persisted record. The activation entry references the exact run pair.
If the compared results contain more than one known model ID for the same
stage, the pair is ineligible. Unreported model IDs remain unknown and are visible.
Treat deterministic-only cases as having no judge verdict requirement. A passing
judge result has no effect on a deterministic safety outcome.
