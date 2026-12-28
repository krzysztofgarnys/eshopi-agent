# Feature Specification: Skills Registry & Capability Gap Detection

**Feature Branch**: `016-skills-registry-capability-gaps`

**Created**: 2026-12-28

**Status**: Approved with clarifications

**Input**: Maintain a registry of implemented skills, match requests to existing workflows, record genuine capability gaps, and report available and missing capabilities in Telegram.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - Get the requested work or a clear explanation (Priority: P1)

As the authorized Telegram user, I want the agent to recognize work it already supports and tell me what blocks it when the request cannot proceed, so I know whether to clarify, authorize, configure, or check an existing operation.

An independent test submits a supported request, a denied request, a configuration-blocked request, an ambiguous request, and a request that fails after matching. Compare the responses and verify that none creates a capability gap.

1. **Given** a request that matches one implemented skill, **when** the user submits it, **then** the existing workflow handles it with the same validation, scope, confirmation, and execution behavior.
2. **Given** an implemented action that lacks permission or requires confirmation, **when** the user requests it, **then** the agent preserves the existing denial or confirmation path and records no gap.
3. **Given** an implemented action with missing or disabled configuration, **when** the user requests it, **then** the agent identifies a configuration problem using a safe explanation and records no gap.
4. **Given** an unclear action, an unresolved target, or multiple plausible interpretations, **when** the user requests work, **then** the agent asks for clarification or uses the workflow's existing target-resolution response. It records no gap.
5. **Given** a known skill that returns a failure or uncertain result, **when** the agent responds, **then** it preserves the workflow's failure and recovery behavior and records no gap.

### User Story 2 - Record genuine capability gaps (Priority: P1)

As the authorized Telegram user, I want clear requests for unsupported work to be remembered, so I can review what capabilities are missing later.

An independent test submits a clear request for an unsupported action, replays the same update, and restarts the service before checking the saved gap.

1. **Given** a clear, actionable request that no implemented skill covers, **when** the authorized user submits it in the private chat, **then** the agent explains the missing capability and durably records a safe description of the gap. It performs no external action for that request.
2. **Given** a gap has already been saved for an incoming request, **when** the same update is replayed, **then** it creates no second gap record. A distinct request for the same capability may be recorded separately.
3. **Given** matching cannot determine the requested action because of a provider failure, invalid model output, or unavailable registry, **when** the request is handled, **then** the agent uses a safe fallback and records no gap.
4. **Given** a genuine gap but persistence is unavailable, **when** the agent responds, **then** it distinguishes the unavailable save from a saved gap.

### User Story 3 - See capabilities and recorded gaps in Telegram (Priority: P2)

As the authorized Telegram user, I want a readable view of what the agent can do and the gaps it has recorded in my chat, so I can choose a supported workflow or review unmet needs.

An independent test uses a deployment with an enabled skill, a disabled implemented skill, and a saved gap. It requests a capability report and a gap report, then repeats the requests from an unauthorized scope.

1. **Given** a mix of enabled and disabled implemented skills, **when** the user asks what the agent can do, **then** the report identifies the implemented skills, describes the work they support, and indicates configuration blockers that can be safely reported. It explains any applicable approval requirement without implying that the current request is authorized.
2. **Given** gaps saved in the authorized chat, **when** the user asks what capabilities are missing, **then** the report shows the scoped saved gaps with safe descriptions. For an empty history, it states that there are no recorded gaps.
3. **Given** an unauthorized user, another chat, or another bot identity, **when** it requests a report, **then** it receives no protected report and cannot create gap records for the authorized scope.

### Edge Cases

- A clear request for automatic replies can expose a genuine gap even though drafting and manually confirmed sending are supported. A request to send a reply awaiting confirmation is a supported action with an approval requirement.
- A disabled feature, missing mailbox, expired confirmation, stale draft revision, timeout, or uncertain delivery has its existing disposition. None is evidence of a missing skill.
- Ordinary conversation, hypothetical questions, mail content, and malformed, ambiguous, or mixed requests cannot create gaps merely because a tool did not match. If a mixed request cannot be safely resolved through existing workflows, clarify which action the user wants.
- A gap report whose history cannot be read reports unavailability. An empty history means only that the current scope has no recorded gaps.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: Maintain a registry with a stable identifier, display name, supported actions, and applicable configuration or approval prerequisites for each in-scope implemented skill. Every registered action must correspond to an existing workflow.
- **FR-002**: Match actionable requests from the authorized private Telegram chat against the implemented capabilities. Preserve existing explicit command, callback, and confirmation routing. Ordinary conversation remains available under its existing settings.
- **FR-003**: Use the existing business workflow for a supported action. A match must not grant authority or bypass current authorization, configuration, target validation, or explicit confirmation. No new external action is authorized by this feature.
- **FR-004**: Distinguish a missing capability from absent permission or approval, invalid or missing configuration, ambiguity or unresolved targets, and execution failure or uncertainty. Report only what can be safely disclosed in the current scope. An inconclusive match must not be recorded as a gap.
- **FR-005**: Record a gap only for a clear, actionable request made by the authorized user when no implemented capability covers the requested action. A rejected or unclear request, failed inference, missing tool proposal, or error from a known workflow is insufficient evidence.
- **FR-006**: Persist genuine gaps in PostgreSQL so they survive restart. Each record must link the authorized request scope and a replay-safe request reference to a safe capability description and recorded time. Reprocessing the same update must not duplicate the record. A failed write must not be described as saved.
- **FR-007**: Restrict gap writes and reports to the existing authorized actor, private chat, and bot scope. Keep raw request text, email content, credentials, personal addresses, and provider error details out of gap storage and reporting.
- **FR-008**: Provide Telegram views of implemented capabilities and recorded gaps. Distinguish an implemented but blocked capability, an empty gap history, and unavailable gap history. The `/skills` and `/gaps` reports are read-only, require no LLM call, and do not run the listed workflows.
- **FR-009**: Runtime requests, model output, and gap records must not generate skills, modify code, install plugins, change permissions, or activate changes. Registry maintenance follows the existing human-reviewed change process.

### Key Entities *(include if feature involves data)*

- **Implemented skill**: A named, supported action or group of actions with a stable identity, user-facing description, existing workflow, and applicable prerequisites. Implementation, current configuration, and authorization are distinct facts.
- **Request disposition**: The supported action and its current status, a genuine missing capability, or an inconclusive request that needs clarification or fallback.
- **Capability gap**: A durable record with a safe capability description, authorized scope, request reference for replay protection, and recording time. It conveys unmet demand and grants no authority.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: In a scripted walkthrough, every registered action resolves to an existing workflow and every supported example exercises its existing approval and execution rules.
- **SC-002**: In the disposition test matrix, permission, configuration, ambiguity, and execution-failure examples each produce the expected response category and create zero gap records. The same holds for an inconclusive match caused by an unavailable provider or registry.
- **SC-003**: A clear unsupported request produces one saved gap, zero external effects, and remains visible after restart. Replaying its update leaves the count at one. A failed write produces no saved claim.
- **SC-004**: The authorized user can obtain both reports in the existing Telegram chat. The capability report distinguishes enabled and disabled implemented skills, and the gap report correctly shows scoped records or empty or unavailable status. Unauthorized-scope tests disclose zero records and create zero gaps.
- **SC-005**: Verification finds no raw request, email content, address, credential, or provider error detail in persisted gap records or rendered gap reports.

## Assumptions

- The initial registry covers user-facing operational workflows already exposed in Telegram, such as task management, scheduled reminders, mailbox monitoring and classification, mail discovery, reply drafting and feedback, confirmed email sending, and delivery status. Existing operator-only account provisioning, credential handling, and prompt evaluation, improvement, or activation remain operator workflows. This feature does not expose them as Telegram actions.
- MVP gap detection uses a small human-reviewed vocabulary of normalized capability IDs and aliases. Previously unknown capability categories cannot be recorded as named gaps. When the request cannot be safely matched to an approved gap identifier, ask for clarification or use the existing fallback and create no observation.
- The registry represents capabilities shipped with the application. This draft assumes no runtime interface for adding, removing, or enabling skills. An enabled skill can still require scoped authorization or explicit confirmation.
- The product vision describes earlier MVP limits. For runtime coverage this specification uses the current implementation, [architecture](../../docs/architecture.md), [operator guide](../../README.md), and [post-refactoring verification](../../docs/final-architecture-review.md). Existing tool and handler registrations guide matching, while literal reply commands, task confirmations, and Worker execution remain authoritative for their respective workflows.
- Later implementation must follow the [constitution](../../.specify/memory/constitution.md), [AGENTS.md](../../AGENTS.md), and the refactored boundaries. Keep Telegram presentation, existing workflow coordination, persistence, and provider communication separate with straightforward code. Preserve developer-authored comments marked `# ##` verbatim and in their logical context.
