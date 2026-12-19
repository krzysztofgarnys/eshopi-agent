# Implementation Plan - Conversational Context and Automatic Result Delivery

**Branch** `011-conversational-result-delivery` | **Specification** [spec.md](spec.md)

**Review status** — The user approved the specification, MVP defaults, implementation plan and tasks.

## Summary

Extend the existing Telegram email-reply flow with durable result delivery and scoped
context. The Bot enrolls each new Feature 010 operation and confirmed reply delivery
when it saves the existing record. A bounded Bot background task posts completed
results using safe, authorized reads. The Worker continues IMAP, model and SMTP work.
Text and inline controls resolve to typed targets and use the same domain operations
and exact send confirmation as the existing commands.

## Technical Context

| Area | Decision |
|---|---|
| Runtime | Python 3.13, existing async Telegram Bot and independent Worker. |
| Dependencies | Reuse python-telegram-bot, SQLAlchemy, Alembic and existing Pydantic contracts. Add no packages or services. |
| Storage | Add scoped conversation state, short-lived views and a result-notification ledger to PostgreSQL. Reuse Feature 010 references, drafts, payloads, operation results and Feature 009 delivery status. |
| Processing | Keep one bounded Bot notification loop beside long polling. Process only records enrolled after activation and only for the configured actor and bot. Durable fences cover restarts and competing processors. |
| Rollout | Add a default-off Bot setting `ESHOPI_CONVERSATIONAL_REPLIES_ENABLED` and protected profile parameter `-ConversationalRepliesEnabled`. Enabling requires Feature 010 and existing Bot task management. No extra Worker setting or app credential. |
| Scope | Discovery, draft management and linked SMTP delivery results in the existing authorized private chat. A limited bilingual intent grammar covers the documented forms. |

## Constitution Check

| Principles | Design and verification |
|---|---|
| I–II | One reply-workflow adapter and reusable scoped context and result primitives. Store references and outcomes in existing PostgreSQL. Use the existing Bot client. |
| III, IX–X | Approved spec, reviewed plan and tasks before implementation, update operator docs and acceptance evidence in the change. Human review before merge. |
| IV | Test English and Polish, concurrency, restart, expiry, authorization, privacy, ambiguous dispatch and legacy entry points. Run full locked QA and PostgreSQL suites. |
| V–VI | Check the relevant permissions and exact revision at each action or protected output. Keep role boundaries, scoped callbacks and direct final confirmation. |
| VII–VIII | Persist a one-post fence and safe outcomes, plus bound Telegram message IDs when verified. Correlate requests and results without body or credential logging. |

Post-design review found no exception. See the [design decisions](research.md) and
[record invariants](data-model.md).

## Project Structure

- [Research and decisions](research.md)
- [Data model and roles](data-model.md)
- [Telegram interaction contract](contracts/telegram-replies.md)
- [QA and E2E guide](quickstart.md)
- [Implementation tasks](tasks.md)
- `src/eshopi_agent/bot/runtime.py` and `bot/task_management.py` — private callback and
  reply-to routing, bounded notification loop, and existing confirmation handling.
- `src/eshopi_agent/bot/` — scoped context and notification stores, bilingual intent
  parsing and typed email reply integration. Preserve literal command precedence.
- `src/eshopi_agent/shared/`, `alembic/versions/` and `docs/credential-store-grants.sql`
  — additive mappings, revision metadata and narrow access grants.
- `src/eshopi_agent/worker/email_reply_repository.py` and
  `src/eshopi_agent/worker/openai_email_reply.py` — record the exact published revision
  and generated courtesy paragraphs that can safely be shortened.
- `scripts/setup-env.ps1`, `scripts/validate-launch.py` and `tests/` — protected feature
  switch, deployment checks, contract and PostgreSQL coverage.

## Execution

1. **Foundation.** Add migration and role grant tests. Add the Bot-only switch,
   existing-role startup checks and reversible configuration. Existing deployments
   opt in after upgrading and applying grants.
2. **Results.** Enroll notices atomically during new reply operation or linked SMTP job
   insertion. A bounded Bot loop selects ready terminal outcomes, prepares a localized
   safe view, checks live scope and permissions, commits its dispatch fence, and uses
   the existing client for one post. Settle results with a verified message ID, a
   definitive failure, or uncertainty. Reclaim expired claims only before dispatch.
   Preserve existing lookup commands and durable SMTP outcomes.
3. **Context.** Parse documented English and Polish forms and trusted reply-to anchors.
   Maintain one scoped focus or clarification and immutable displayed ordering.
   Bind actions to the exact source and current revision inside the domain mutation.
   Implement shorter drafts by removing marked generated courtesy paragraphs while
   preserving all substantive text. Ask for a literal rewrite when safe shortening
   is unavailable. Reuse regeneration for supported instructions and language changes.
4. **Controls and confirmation.** Bind opaque tokens to the exact confirmed Bot
   message, target, action, scope and revision. Use the same typed operations as text.
   Send and discard buttons issue existing preview semantics. Require a direct
   reply with `/confirm` for the final email, using the existing expiry and one-time
   SMTP behavior. Keep the existing signing key lifecycle, so Bot restart requires
   a fresh preview even while context can survive.
5. **Verification.** Run the full locked harness and disposable PostgreSQL suite.
   Run the operator E2E on authorized synthetic mail and leave unperformed cases
   pending. Include compound races for replay, expiry, edits and revocation.

## Complexity Tracking

No exceptions proposed. One PostgreSQL-backed result ledger and one Bot sender avoid
a broker, a general skill registry or another process.
