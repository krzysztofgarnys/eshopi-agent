# Implementation Plan: Skills Registry & Capability Gap Detection

**Branch**: `016-skills-registry-capability-gaps` | **Date**: 2026-12-28 | **Spec**: [spec.md](spec.md)

**Review status**: Implemented and verified locally. Final GO after project-owner approval and the [explicit fresh-scope waiver](quickstart.md#human-approval-and-waiver). Required CI must pass before merge.

## Semantic extension design before the confirmation follow-up

This section records the earlier design. The confirmation follow-up below supersedes its capture and hint lookup paths. The original plan below records the exact-phrase baseline. The [data model](data-model.md) and [Telegram contract](contracts/telegram-capabilities.md) cover the extension.

1. **Keep the ingress gates.** Preserve trusted private origin, authorization, protected-input checks, contextual routing, selections, SMTP body isolation and confirmation precedence in Bot runtime and `TaskManagement.propose`. Recheck scope and original delivery TTL before capture, including after a provider call. Replace the exact gap aliases. Preserve existing explicit workflow routing. Reports branch before interpretation.
2. **Interpret once.** Add a non-executable interpretation function alongside the existing executable definitions in the eligible operational-text call to `FunctionProposer.propose`. Supply compact trusted descriptions of implemented outcomes (including disabled workflows), reviewed gaps and bounded scoped pending candidates. Reuse the current provider adapter, single-proposal contract and deadline. Avoid separate translation, embedding, judge or retry calls. Omit the interpretation function on ineligible routes.
3. **Validate before dispatch.** Parse a strict schema with an implemented, missing or ambiguous disposition. A missing proposal for either a known or new category requires source evidence for one actionable request and valid canonical metadata. Resolve these against trusted capability descriptions and coverage rules, including literal-only workflows. A plausible implemented match with an unresolved target requires existing guidance or clarification. Use local configuration, policy and actual workflow outcomes to determine blockers and failures. Missing, malformed, contradictory or multiple proposals take the existing fallback. Consume interpretation metadata before the executable tool registry. Existing operational proposals continue through existing validation.
4. **Canonicalize safe metadata.** For known IDs use the trusted label. For discovery, compose previously unseen categories from reviewed generic action, object and qualifier terms. Map multilingual equivalents to canonical terms while retaining material qualifiers. Derive a dotted ID and plain English label locally. Accept proposed IDs and descriptions only if they match that pair after bounded case and whitespace normalization. Reject collisions with a different meaning, unknown terms, sensitive literals, control characters, markup, extra fields and oversized inputs without truncation. Enforce the existing PostgreSQL ID grammar and limits of 64 characters for IDs and 120 for labels at the repository boundary. Unrepresentable concepts fall back safely.
5. **Keep one ledger and transaction owner.** Extend `PostgresCapabilityGaps.record` in the conversation persistence module. Preserve scope, digest primary key, insert-on-conflict, database time and saved/duplicate/unverified outcomes. Migration `0015_semantic_gap_categories` adds storage with scoped candidate identities unique by normalized outcome and an optional scoped candidate reference on observations. Existing 0014 rows remain reviewed and keep their original keys and labels. Resolve or insert a candidate and append its observation in the same dedicated transaction. On replay roll back any candidate created for that duplicate delivery. Use unique constraints and a consistent lock order for concurrent inserts. Keep all provider work outside this transaction.
6. **Review and resolve duplicates.** The deployment-owner module `eshopi_agent.review_capabilities` provides commands to list scoped candidates and counts, approve a canonical ID and label, map a candidate to an equivalent reviewed target or reject it. A matching outcome should reuse an existing identity. A similar ID alone cannot merge distinct outcomes. Review resolves provisional duplicates missed during inference. In a separate privileged transaction verify that the scoped merge target is a final approved identity, lock and recheck the source candidate, then record the decision, reviewer and database time. Final targets are immutable and require no write lock. Repeated identical decisions are idempotent and conflicting decisions fail. Rejected identities remain suppressed. Grant the Bot only necessary reads and inserts. Restrict decision writes to the owner and preserve Worker and credential-role boundaries.
7. **Report from reviewed mappings.** In one scoped read, resolve legacy reviewed rows directly and candidate rows through approved mappings. Group by final ID, count each delivery once and use reviewed labels. Preserve current ordering, message bounds and empty versus unavailable responses. A merge changes grouping without rewriting history or replay keys. The skills catalog stays independent of storage and category review.
8. **Verify after approval.** Run the [scenario matrix](semantic-test-scenarios.md), routing regressions, populated 0014 migration checks, role probes and locked QA. Update the schema inventory, grants, contract and operator guide alongside implementation. Compare developer-marked comments and logical locations against the starting tree.

### Approved decisions

Use a deployment-owner review command, withhold pending demand from `/gaps`, and apply a temporary safe vocabulary boundary for discovery. The latter allows new combinations immediately. Entirely new concepts require reviewed generic terms before capture. Broader discovery or another reviewer would require a revised design.

## Original implementation plan (historical)

### Summary

Show the authorized Telegram operator which tasks the application already supports and which unsupported requests have been recorded. Keep the skill registry code-defined and human-maintained. Derive implemented capabilities from existing declarations wherever possible. Use an explicit, conservative match to safe normalized gap identifiers. Store individual observations and report the count per capability without loosening current routing, authorization, or transaction rules.

## Technical Context

| Area | Plan |
| --- | --- |
| Runtime | Existing Python 3.13 Bot and independent Worker. Feature 016 runs in the Bot's existing PostgreSQL-backed task mode. |
| Dependencies | Reuse python-telegram-bot, the existing tool proposals, SQLAlchemy, PostgreSQL and Alembic. No dependency or provider configuration changes. |
| Storage | One additive observation table, scoped to actor, chat and bot. The existing Bot role receives the minimum read and insert access. |
| Reporting | Approved exact `/skills` and `/gaps` commands in the authorized private chat. Neither command makes an LLM call. Show disabled but implemented features in the catalog and exact grouped counts for saved observations. |
| Safety | Protect input and preserve explicit commands, callbacks, pending selections and confirmations. Conclusive unsupported recognition uses reviewed labels and aliases. Inconclusive input takes the existing fallback. |
| Testing | Pure matching and validation tests, Bot routing tests, disposable PostgreSQL role and replay tests, and the locked QA suite. |
| Scope | The current single authorized operator. The reviewed gap vocabulary is an approved MVP limitation. Previously unknown capability categories cannot be recorded as named gaps. Use clarification or the current fallback when no approved gap ID can be safely identified. No runtime registry administration. |

## Constitution Check

| Principles | Design and verification |
| --- | --- |
| I, II and IX | Reuse registration sources and existing handlers. Add only a read-only capability projection, a small matching step, and one focused persistence module. Update operator documentation with the confirmed behavior during implementation. |
| III and X | Preserve the approved [specification](spec.md) and record the clarifications in this plan and its design artifacts. Human plan approval precedes the task and implementation gates. |
| IV and VII | Cover routing precedence, scope denial, replay, restart, concurrent writes, ambiguous storage outcomes, and existing workflow regressions. |
| V and VI | Preserve original scope and authorization checks. New reports are read-only and matching grants no permission. Raw input, model output and sensitive details stay out of observations and report rendering. |
| VIII | Correlate safe outcome codes with the existing request identity. Record validated identifiers and PostgreSQL time. Omit request content and provider diagnostics. |

Post-design review found no exception. The [data model](data-model.md) defines the write boundary, and the [Telegram contract](contracts/telegram-capabilities.md) defines scope and outcomes.

## Project Structure

### Documentation

- [Research and decisions](research.md)
- [Data model and permissions](data-model.md)
- [Telegram contract](contracts/telegram-capabilities.md)
- [Validation quickstart](quickstart.md)

### Source code touchpoints

| Location | Responsibility |
| --- | --- |
| [Bot runtime](../../src/eshopi_agent/bot/runtime.py) | Wire reports behind existing private-chat ingress authorization and existing task mode. Preserve higher-priority branches and the final reply target recheck. |
| [Task interpretation](../../src/eshopi_agent/bot/task_management.py), [tool declarations](../../src/eshopi_agent/bot/task_tools.py), and [executor](../../src/eshopi_agent/bot/tools.py) | Project existing registrations into the catalog before configuration filtering. Keep model-facing active tool names, descriptions, argument schemas and executable handlers unchanged. |
| [Literal reply commands](../../src/eshopi_agent/bot/email_reply_commands.py) and [conversational replies](../../src/eshopi_agent/bot/conversational_email_replies.py) | Reuse the current command or intent declarations and feature flags as appropriate. These routes retain their precedence and authorization. |
| Proposed `bot/capabilities.py` | Combine read-only capability descriptions, positive gap recognition, validation and Telegram formatting. Use existing tools and handlers for execution. |
| Proposed `persistence/conversation/capability_gaps.py` | Own the observation mapping, transaction-scoped writes and aggregated reads. Use the canonical metadata and database clock. |
| [Alembic](../../alembic/env.py) | Register the mapping and add one migration after `0013_prompt_improvement`. Follow existing role grants and schema verification conventions. |
| [Worker runtime](../../src/eshopi_agent/worker/runtime.py) and [integrations](../../src/eshopi_agent/integrations) | Keep the current scheduled handlers and provider adapters. Reference existing task kinds where useful instead of importing Worker runtime into Bot. |

## Implementation approach

1. **Project capabilities from their declarations.** Attach safe display metadata beside existing registrations when useful. Derive disabled status from the same applicability checks that control registration. Where an optional store is absent, use declaration metadata without binding a handler. Reference existing literal command names or shared task types for entry points that do not use the tool executor. Keep any capability grouping in this read-only projection.
2. **Preserve routing and match conservatively.** Keep callbacks, feedback anchors, `/start`, `/confirm`, literal and contextual reply paths, active numbered selections and SMTP parsing on their established paths. Place gap recognition only in the eligible operational-text branch after its validation and precedence checks, before ordinary model interpretation. Use positive matches to reviewed, unambiguous unsupported action forms with no current workflow equivalent. Only report disabled configuration for a safely identified implemented action using trusted runtime flags. Keep the existing downstream failure, clarification, permission and confirmation responses.
3. **Record each authorized observation.** Use the original trusted inbound request identity, excluding numeric followups and contextual updates already consumed by other routes. Resolve aliases to a stable identifier and derive the display text from reviewed code. Validate the pair before calling persistence. Open a dedicated transaction for the observation only. A replay or concurrent delivery cannot add another observation. A database error must not be reported as a successful save.
4. **Report from the same scope.** Render the catalog and group persisted gaps by normalized ID, with a count for each group. Keep attached labels safe and deterministic. Use the existing Telegram send path and size bounds. Distinguish an empty result from an unavailable read.
5. **Verify compatibility.** Compare existing tool definitions, routing precedence, authorization checks and transactions with their current tests. Inspect any diff to files containing `# ##` comments and confirm that the original wording, placement in the logical flow, and associations are preserved. No Worker or provider communication change is expected.

See the [quickstart](quickstart.md) for the acceptance matrix and commands. The approved report commands run in the existing task mode without LLM calls.

## Implemented validation correction

Keep semantic interpretation in the existing proposer call. Explain inbound source versus outbound destination in the prompt. Remove direction-neutral words from competing-action evidence and keep literal span, registry, vocabulary and qualifier checks. Audit fixed rejection categories. Preserve distinct clarification and provider-failure paths for hypothetical requests.

## Previous pre-merge review follow-up (historical)

Require a conservative affirmative request form grounded in the reviewed action vocabulary before recording a gap. Check complete-request action contradictions independently of the proposed evidence. Keep the existing single proposer call. Give the optional category-hint read a separate 150 ms deadline and proceed without hints on timeout.

## Confirmed gap capture

The existing function selector interprets the full EN/PL message using the
catalog and safe vocabulary. A strict proposal identifies an implemented
reference, one affirmative missing capability, or an ambiguous request.
Application code checks field combinations, registry conflicts and canonical
metadata. Phrase-specific request validation and the PostgreSQL hint read
are removed. A missing proposal can only prepare a signed, five-minute
`record_capability_gap` preview. A direct authenticated `/confirm` revalidates
the ID before observation capture using the original delivery identity. The
operation is internal and has no executable tool registration. Owner category
review, the database schema and the existing reports are unchanged.
