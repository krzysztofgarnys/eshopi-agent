# Research: Prompt Improvement Agent

## Evidence and permissions

Use Feature 013 rating and reason columns and Feature 014's prompt version pins. For replies, match feedback to the exact operation that produced the rated revision. Match the output revision, and use the generation or regeneration publish conditions to exclude operations that reused an existing draft. Ignore legacy null pins, ambiguous ownership, manual edits, and other versions. Use existing source and reply-grant checks under the same stored scope. For classification, use evaluation failures because Feature 013 provides no direct rating flow.

Feature 013 keeps the rating, predefined reason, and exact revision key under its audit retention boundary. Supersession, discard, outbound handoff, and draft expiry clear comments through the existing cleanup paths. Draft expiry also deletes the payload and leaves the draft metadata used for attribution. Feature 014 already permits authorized use of safe rating and reason metadata to identify evaluation themes. Draft and Telegram view expiry apply to content access and rating submission. Retained structured evidence follows the audit boundary. See [Feature 013's data model](../013-execution-evaluation-feedback/data-model.md), [draft expiry cleanup](../../src/eshopi_agent/worker/email_reply_repository.py), and [Feature 014 FR-003](../014-prompt-versioning-ai-evals/spec.md#functional-requirements).

Use the protected deployment-owner command with one explicitly selected current reply AI grant. Retained historical ratings are eligible when their original scope, original grants, and exact prompt attribution can still be verified. Missing, revoked, replaced, or out-of-scope authorization excludes the row. Revalidate the same source records before consuming their projection and before reporting feedback-derived findings. The provider opt-in remains a separate per-invocation authorization for model processing. Reuse the retained rows in place and preserve existing deletion and retention policies.

This design uses the existing authorization records and avoids a new feedback store, message access, an actor mapping between Telegram and PostgreSQL, and a new authorization service. Selecting a grant narrows evidence access. The caller still needs existing operator authority and current grant scope.

## Candidate generation and scope

Reuse the tool-free path of `OpenAITextGenerator` and the current protected endpoint, provider-only environment, transport settings, and no retry behavior. Request one bounded addendum in a strict proposal format, with refusal and failure handling isolated from conversation callers. Keep baseline instructions intact and validate combined text using the same protected-content checks as manual registration. The proposal type identifies the requested capability. Reject mismatched capability, extra fields, and overt instructions to perform external actions, override protections, or change the output contract. Existing provider response schemas, validators, permission checks, and synthetic safety evaluations remain the enforcement mechanisms. Free-form instruction text is never an authority input.

A narrowly scoped addendum is easier to inspect than a full rewrite of safety and capability instructions. The single call carries only baseline instructions and allowed counters, reason categories, and synthetic case identifiers. No agent tools or iterative tuning loop are needed.

## Datasets, evidence matching, and budgets

Use Feature 014's packaged datasets, immutable content identity, and existing checks and judge rubric. Review synthetic scenarios and expected outcomes independently. Keep the original revision available and publish the extension with all its cases and checks retained. Reuse the evaluation runner for both sides on the same captured definition and configuration. Filter prior scored failure evidence to the exact baseline, compatible capability and configuration, and verified packaged definitions. A compatible parent revision can inform a proposal when its cases and checks are retained unchanged in the selected extension. Prior reports never substitute for either fresh run.

Keep reviewed feedback reason code and case ID pairs in the packaged reply revision. Compute uncovered themes by set difference against the observed authorized reason codes. This uses the existing dataset review and revision process and needs no separate registry, database table, or model judgment. Include populated pairs in the content identity and preserve the prior hash representation for datasets with no pairs. Successful evaluation proves results only for the reviewed cases. A theme without an explicit pair remains uncovered even when every case passes.

Use the existing proposal adapter's 512-token cap and 10-second limit and the existing per-run evaluation limits. Bound evidence to 100 recent rating keys and 10 recent candidate evidence reports for the baseline, using deterministic ordering. Invalid, stale, and unavailable evidence becomes a gap. The limits keep the local operation bounded without introducing a background worker.

## Recommendation and activation

Reuse Feature 014's comparison, including verified content, report coverage, effective models, and candidate safety. Distinguish invalid comparison evidence from a complete comparison with a candidate safety failure. Count case flips and paired applicable criterion flips. Missing required verdicts make the evidence incomplete. A criterion legitimately absent after deterministic rejection has no paired verdict, and the deterministic case result still participates in comparison.

For a current, complete, comparable result, require a fail-to-pass change, zero pass-to-fail changes, and passing candidate safety for a favorable recommendation. Report no improvement for a result with zero gains, with safety failures or regressions called out when present. A result with gains and a regression or safety failure recommends keeping the baseline. An incomplete, mismatched, or stale pair is inconclusive.

A version label alone cannot detect activation followed by restoration to that same version. Associate each improvement candidate with its captured activation and finished pair. Inside Feature 014's existing activation lock, recheck those links for improvement candidates, then apply its existing eligibility and safety rule. An eligible comparison and a favorable quality recommendation serve different purposes under the approved specification. An explicit authorized operator remains responsible for any activation.

## Audit and interruption

Use one additive owner-only PostgreSQL record so early exits and incomplete runs can be traced even when they create no evaluation row. Commit candidate registration and its audit association together to avoid an unassociated candidate after interruption. Keep paired evaluations and activation history in their existing Feature 014 tables. Record stable reason codes and references. Keep evidence projections in memory.

Use short database transactions and recheck permissions before each authorized use. Let existing database statement and lock deadlines bound individual operations. On recoverable failure or cancellation, attempt bounded finalization and return a safe outcome with available identifiers. After a hard stop, an unfinished record is ineligible and can be identified as interrupted or unverified from its age and stored stage. Restarting requires a new operator request and never resumes provider or production work automatically.
