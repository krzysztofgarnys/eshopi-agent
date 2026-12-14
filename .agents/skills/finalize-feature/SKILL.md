---
name: finalize-feature
description: Finalize an implemented feature by recording verified smoke results, checking release evidence, and confirming readiness for human review.
---

# Finalize an implemented feature

Follow [AGENTS.md](../../../AGENTS.md) and its linked constitution. Identify the feature
branch, specification, acceptance evidence, and existing pull request. Keep private local
`.env` files unread.

1. Update the feature quickstart with confirmed manual smoke-test results. Identify the
   evidence source, mark only verified cases as passed, and leave all other cases pending
   or record a confirmed failure. Document known limitations and remaining technical debt.
2. Check that the README, quickstart, tracked configuration examples, and workflow agree on
   setup, defaults, and commands. Compare the changes to the specification and surface
   behavioral defects that require separate implementation work.
3. Review the feature branch's commits relative to the PR base, along with the pending diff,
   for accidentally committed secrets. Inspect tracked configuration examples and any files
   about to be staged. Use redacted scan output and report findings by location only. Stop
   publication if a credible secret is found.
4. Rerun the complete [README QA sequence](../../../README.md#development-setup), including
   the [separate PostgreSQL suite](../../../README.md#run-postgresql-integration-tests) against
   a disposable database. Use the existing [quality workflow](../../../.github/workflows/quality.yml)
   as the CI reference. Report failed and blocked checks.
5. After required local checks pass, commit or push finalization changes only with explicit user
   authorization for each action. Verify GitHub Actions for the current PR head commit. Report
   readiness for human review, including evidence, pending checks, limitations, and the PR link.
   Leave all merging to a human reviewer.
