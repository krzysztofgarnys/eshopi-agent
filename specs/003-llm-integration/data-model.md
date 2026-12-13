# Configuration and Context Model

No application data is persisted. Keep the existing single-user and private-chat boundary.

| Field | Constraints |
|---|---|
| `LLMSettings.enabled` | `ESHOPI_LLM_ENABLED` defaults off and enables provider access only when explicitly true. Invalid values never enable access. |
| `LLMSettings.api_key` | `OPENAI_API_KEY` is required and nonblank when enabled. Transport authentication only. Exclude from representations, logs, prompts, and output. |
| `LLMSettings.model` | `OPENAI_MODEL` is required and nonblank when enabled. The operator chooses a model available to their project. |
| `LLMSettings.system_prompt` | `ESHOPI_SYSTEM_PROMPT` overrides the built-in short conversational instruction. Optional, at most 2,000 characters. Reject configured credential values. |
| `ConversationHistory.turns` | At most six successful pairs for the authorized chat, oldest first. Evict whole pairs, reset on restart or a different chat target, and append only after confirmed delivery. |
| `Turn.user_text` | Nonblank ordinary authorized text, at most 2,000 characters. Oversize or configured-secret content is rejected before egress. |
| `Turn.assistant_text` | Plain text, at most 2,000 characters including any truncation marker. Reject empty, incomplete, or configured-secret output. Store only the delivered text. |
| `GenerationRequest.deadline_seconds` | Whole-call cap of 10 seconds, no implicit retries. Provider output capped at 512 tokens. |

Only the configured instruction and bounded text inputs cross the provider boundary. Trace
authorization, generation outcome, and delivery using safe event metadata in application logs.
