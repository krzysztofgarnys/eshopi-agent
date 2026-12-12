# eshopi-agent Constitution

## Core Principles

### I. Simplicity and YAGNI

Use the simplest design that meets the acceptance criteria. Introduce abstractions,
dependencies, or extension points only when a current requirement justifies them.

### II. Modular Architecture

Give each module one clear responsibility and an explicit interface. Keep business rules
independent of model providers and external services so integrations can change in isolation.

### III. Specification-Driven Development

Before implementing any feature, document its requirements and testable acceptance criteria.
Update the specification before implementing a change in scope.

### IV. Automated Testing

Cover business rules and critical workflows with automated tests. Verify successful outcomes,
relevant failure paths, and authorization denials. Add regression tests for defects in these areas.

### V. Security by Design

Store credentials securely with access restricted to authorized users and components.
Never request credentials through ordinary Telegram messages or expose credentials in logs,
LLM prompts, or source control. Treat external messages as untrusted data. Validate their
contents before use and never let them override user policies.

### VI. Human Oversight

Every external action requires explicit authorization under a user-defined policy.
Application code must enforce authorization independently of LLM decisions.
Users may grant persistent, scoped, and revocable authorization for recurring tasks.
Actions within the scope of an active authorization require no individual approval.
If authorization is absent or ambiguous, or the policy requires individual approval for
the action, pause and obtain human authorization before proceeding.

### VII. Reliable Background Tasks

Persist task progress and outcomes across restarts. Make retries idempotent so repeated
execution cannot duplicate effects. Limit retries to transient failures and surface unresolved
errors with enough context for recovery.

### VIII. Observability

Trace critical workflows, authorization decisions, and external actions from request to outcome.
Record the time, initiating actor, operation, and result under a shared identifier. Omit secrets
and unnecessary message content.

### IX. Maintainability

Update affected specifications, usage instructions, and operational documentation in the same
change as the behavior they describe. Verify documented examples against the implementation.

### X. Human Review Before Merge

A human reviewer must inspect and approve every change before merge. Automated checks and
AI reviews can inform that decision but cannot grant approval.

## External Action Safeguards

Check the action, target, and scope against current permissions immediately before execution.
If a timeout leaves the outcome uncertain, verify whether the action took effect before
retrying. If verification is impossible, pause for human review.

## Change Review

For each feature, link the specification to evidence that its acceptance criteria are met.
Before approving a change, the reviewer must check applicable principles, test results, and
documentation. Resolve violations before merging.

## Governance

This constitution takes precedence over conflicting project guidance. Propose amendments in
writing with the rationale, affected workflows, and any migration steps. Obtain human approval
before adoption and update the version and amendment date in the same change.

Increment the major version for incompatible changes or removal of obligations, the minor
version for new or expanded obligations, and the patch version for wording clarifications.

**Version**: 1.0.0 | **Ratified**: 2026-12-12 | **Last Amended**: 2026-12-12
