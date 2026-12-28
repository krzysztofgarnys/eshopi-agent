# Telegram Contract for Feature 016

## Scope and routing

The approved exact commands apply in the existing PostgreSQL-backed task mode and the authorized private chat. A denied, group, invalid-origin, or forwarded update receives the existing disposition and cannot create an observation or disclose a report. A feedback-comment reply or callback retains its existing handling. Existing commands such as `/start` and `/confirm` keep precedence and semantics. When task mode is disabled, leave the current unsupported-command handling in place.

## Reports

| Input | Response |
| --- | --- |
| `/skills` | Read-only list of implemented capabilities with safe names, known configuration blockers and applicable approval requirements. A feature absent from the active executable tools can still appear as implemented but disabled. If the projection is unavailable, state that it cannot be loaded. |
| `/gaps` | Read-only list of recorded gaps for the current actor, chat and bot. Show one row per normalized capability and its exact occurrence count. Distinguish no recorded gaps from unavailable storage. |
| Unrelated ordinary conversation | Keep existing behavior. Asking about a hypothetical capability does not record demand. |

Both commands are read-only and run without an LLM call, including when a provider is configured, disabled or unavailable. Use safe plain text and the existing Telegram message-size boundary. Split long output at complete rows using the existing reply path. Catalog entries describe support and prerequisites without asserting target eligibility, authorization or provider health. Counts represent recorded observations, not a prediction of future support.

## Actionable request dispositions

| Disposition | Result |
| --- | --- |
| Supported with prerequisites met | The existing command or tool workflow handles the request. |
| Supported but denied, approval required, misconfigured, or missing a target | Use the existing denial, approval, configuration or clarification path. No gap is recorded. |
| A matched workflow fails or has an uncertain result | Preserve its existing failure and recovery behavior. No gap is recorded. |
| Conclusive missing capability with a validated ID and description | State that the capability is missing. Confirm recording only after the save succeeds. Replay remains one observation. |
| Ambiguous, unsafe or inconclusive match | Use the existing safe fallback or ask for clarification. No gap is recorded. |
| Persistence unavailable or commit unverified | Explain the missing capability when independently established and that recording could not be verified. |

Previously unknown capability categories cannot be recorded as named gaps in the MVP. If an approved gap ID cannot be safely identified, use clarification or the existing fallback and create no observation.

Example group: `Automatic email replies — 2` means two distinct authorized requests resolved to `email.auto_reply`. It does not expose either message.
