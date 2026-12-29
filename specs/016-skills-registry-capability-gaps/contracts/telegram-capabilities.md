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
| Conclusive missing capability with a validated ID and description | Show the validated category in a signed five-minute preview. The authorized operator replies directly with `/confirm` if it matches. Confirm recording only after the save succeeds. Replay remains one observation. |
| Ambiguous, unsafe or inconclusive match | Use the existing safe fallback or ask for clarification. No gap is recorded. |
| Persistence unavailable or commit unverified | Explain the missing capability when independently established and that recording could not be verified. |

Eligible English and Polish requests share the existing function-selection call. A new category is pending owner review only after its first observation is confirmed. Proposal and confirmation authorize no external action. A preview is discarded if ignored and cannot be confirmed after expiry or Bot restart. The Telegram acknowledgment distinguishes pending, reviewed, replayed and unverified capture. `/gaps` includes only reviewed counts. The deployment owner approves, merges or rejects categories outside Telegram. A concept outside the temporary safe vocabulary receives fallback without capture.

Example group: `Automatic email replies — 2` means two distinct authorized requests resolved to `email.auto_reply`. It does not expose either message.
