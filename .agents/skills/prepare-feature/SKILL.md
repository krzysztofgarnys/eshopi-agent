---
name: prepare-feature
description: Prepare a new or revised feature for human approval by drafting its Spec Kit specification, plan, tasks, and consistency analysis.
---

# Prepare a feature

Use [AGENTS.md](../../../AGENTS.md) for repository policy and the
[Spec Kit workflow](../../../.specify/workflows/speckit/workflow.yml) for review gates.
Confirm which feature the user wants to prepare and inspect the branch and existing
artifacts before creating or replacing anything. Keep private local `.env` files unread.

## Required feature branch

Before any step generates or modifies a feature artifact, identify the dedicated branch
for that feature. Create and check it out with `git switch -c <feature-branch>` if it
does not exist. Switch to the existing branch when resuming the same feature.

Run `git branch --show-current` and verify that the result exactly matches the intended
feature branch before proceeding. Never prepare features directly on `main` or from a
detached HEAD. If switching or verification fails, resolve the issue before writing
any files. This applies to specifications, checklists, plans, contracts, task lists,
and Spec Kit's active-feature configuration. Recheck the branch when resuming work
and after any hook or command that changes the checkout.

## Preparation workflow

1. Run [$speckit-specify](../speckit-specify/SKILL.md) with the user's scope. Record testable
   acceptance criteria and explicit assumptions. Surface missing requirements or ambiguities
   that would change scope or behavior. Use [$speckit-clarify](../speckit-clarify/SKILL.md)
   when needed. Pause at the specification review gate if its approval is pending.
2. Run [$speckit-plan](../speckit-plan/SKILL.md) after specification approval. Identify
   tradeoffs, dependencies, risks, and how the design will be verified. Pause at the plan
   review gate if its approval is pending.
3. Run [$speckit-tasks](../speckit-tasks/SKILL.md) after plan approval. Connect implementation
   and test tasks to the requirements and acceptance criteria.
4. Run [$speckit-analyze](../speckit-analyze/SKILL.md) after the tasks are ready. Keep the
   analysis read-only. Report coverage gaps, contradictions, risks, and open decisions.
   Obtain approval for follow-up edits as required by the analysis skill. If the specification
   or plan changes materially, obtain renewed approval at the affected gate.

Resume from the first pending stage after the corresponding human approval. A rejection stops
advancement until the artifact is revised and approved. Summarize the artifacts, approvals,
and blockers. Stop before implementation and request explicit human approval to begin it.
Keep work local. If a configured hook would commit changes, require explicit authorization
before invoking it. If a hook would publish changes, stop and report the conflict.
