---
name: implement-feature
description: Implement a feature with an approved Spec Kit specification and plan, verify it, and prepare a pull request when authorized.
---

# Implement an approved feature

Follow [AGENTS.md](../../../AGENTS.md) and its linked constitution. Verify the feature branch,
specification and plan approvals, task list, and explicit human authorization to implement the
reviewed scope. If approval is missing or no longer covers that scope, pause for review. Check
configured hooks for Git or publication side effects before invoking Spec Kit. Apply the same
authorization and merge rules to hooks as to direct actions. Keep private local `.env` files unread.

1. Run [$speckit-implement](../speckit-implement/SKILL.md) for the approved feature. Implement
   tasks in dependency order. Add and run the required automated tests, then mark verified
   tasks complete.
2. Review the diff against the approved scope and acceptance criteria. Review correctness,
   failure paths, authorization, boundaries for untrusted input, and credential handling
   where relevant. Report findings with locations, fix in-scope defects, and rerun affected
   checks.
3. Update affected documentation and the feature quickstart. Provide reproducible manual
   smoke-test steps with prerequisites and expected results. Mark a test as passed only when
   its result is verified. Record skipped and blocked checks separately.
4. Run the complete [README QA sequence](../../../README.md#development-setup), including the
   [separate PostgreSQL suite](../../../README.md#run-postgresql-integration-tests) against a
   disposable database. Use the existing [quality workflow](../../../.github/workflows/quality.yml)
   as the CI reference. Report any blocked checks explicitly.
5. After required local checks pass, use explicit user authorization for each requested commit,
   push, or pull request creation or update. Verify GitHub Actions for the current PR head commit
   and report the outcome with the PR link. Without publication authorization, report the local
   results and any verifiable CI status. Leave all merging to a human reviewer.
