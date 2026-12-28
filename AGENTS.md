# Agent instructions

## Project context

- Follow the [ratified project constitution](.specify/memory/constitution.md).
- Read the [product vision](docs/product-vision.md) and relevant specifications and product
  documentation before proposing or implementing changes.
- Identify assumptions and unresolved decisions. Ask for clarification when a missing business
  requirement would affect scope or behavior. Never invent business requirements.

## Development workflow

- Follow the [Spec Kit workflow](.specify/workflows/speckit/workflow.yml). Specify the feature,
  plan the implementation, break the work into tasks, then implement.
- Begin feature implementation only after the specification and implementation plan are approved.
- Prefer the simplest maintainable solution. Keep changes in scope and avoid editing unrelated files.
- Never expose credentials or secrets. Follow the constitution's rules for credential handling.

## Code readability and persistence

- Name modules for the capability they own and functions for the action or decision
  they perform. Include the subject and make writes, locks, enqueueing, dispatch
  intent and provider calls clear at the call site. Use names such as
  `draft_revision` and `claim_token` where `revision`, `id` or `row` is ambiguous.
- Keep entry points and transport handlers responsible for wiring, validation at
  ingress, and presentation. Put business rules with the capability and provider
  protocol details in the applicable adapter. Keep database-role ownership visible.
- Put SQLAlchemy mappings, query construction, ORM row mutations, and locked
  authorization queries in the owning persistence module. Locate the transaction
  owner before moving a query or a write. A helper participating in an existing
  atomic operation receives the caller's session.
- Preserve lock order, isolation, authorization rechecks, idempotency keys,
  fenced writes, rollback, ambiguous-commit verification, and retention.
  Keep external calls outside open write transactions according to the existing
  protocol. For example, commit and verify a dispatch intent before submission,
  then record its outcome using the existing claim.
- Keep a workflow readable in its execution order. Use straightforward branches,
  guard clauses where they clarify exits, and descriptive local names. Extract a
  function when it represents a meaningful step, repeated rule, or side-effect
  boundary. Keep a coherent operation together when a split would hide its flow.
- Prefer existing concrete types and ordinary Python values. Use a protocol,
  generic, or extra class when it clarifies a real contract used by current
  callers. Reuse an existing rule only when its inputs, meaning, and transaction
  assumptions match. Keep comments focused on invariants and reasons.
- Keep mechanical moves and behavior changes in separate reviewable diffs.
  Preserve public entry points, contracts, tests, and unrelated work.
  Report the affected workflow, its transaction owner, the applicable regression
  checks, and any unverified behavior in the delivery summary.

## Verification and delivery

- Run applicable automated checks before reporting implementation as complete.
- Report modified files, test results, limitations, and unresolved issues. Identify any checks
  that could not be run.
- Obtain explicit user authorization before committing, pushing, or merging. Follow the
  constitution's human review requirement for merges.

### Developer-authored comments

Comments marked with `# ##` are intentionally written by the
human developer and must be preserved.

- Never remove, rewrite, shorten or translate these comments.
- When moving code, move the associated comments with it.
- Preserve their original wording and logical context.
- If a comment becomes inaccurate or obsolete, request human
  approval before modifying or removing it.
- Verify that all marked comments are preserved during refactoring.