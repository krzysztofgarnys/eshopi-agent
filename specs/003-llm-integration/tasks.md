# Tasks: LLM Integration

**Inputs** ? [specification](spec.md), [plan](plan.md), [research](research.md),
[model](data-model.md), [contract](contracts/conversation.md), and [quickstart](quickstart.md).

**Prerequisite** ? The specification and plan were approved before implementation.

## Phase 1: Setup

- [X] T001 Pin `openai==3.68.0` without extras in `pyproject.toml`, refresh `uv.lock`, and verify locked install compatibility with Telegram and existing tools (FR-007, SC-004).

## Phase 2: Foundational

- [X] T002 Define the async text-only provider protocol and safe failure types in `src/eshopi_agent/bot/llm.py`. Include [GenerationRequest.deadline_seconds](data-model.md#configuration-and-context-model) and keep SDK and Telegram types out (depends on T001, FR-001, FR-005).

## Phase 3: User Story 1 - Have a short conversation (P1)

**Independent test** ? Mock two successful provider calls and confirm the second request uses
the first delivered turn and the configured instruction.

- [X] T003 [P] [US1] Write `tests/test_conversation.py` for two turns, prompt override, pair eviction, no cross-chat context, restart, and no history on failed generation or unconfirmed delivery (depends on T002, FR-001?FR-003, SC-001, SC-003).
- [X] T004 [P] [US1] Write `tests/test_openai_llm.py` for typed input mapping, no storage/tools/continuation, output cap, plain-text extraction, empty/incomplete responses and sanitized SDK errors using a mock client (depends on T002, FR-001, FR-002, FR-005?FR-007, SC-001, SC-004).
- [X] T005 [US1] Add orchestration in `src/eshopi_agent/bot/conversation.py` with [LLMSettings.system_prompt](data-model.md#configuration-and-context-model), [ConversationHistory.turns](data-model.md#configuration-and-context-model), [Turn.user_text](data-model.md#configuration-and-context-model), and [Turn.assistant_text](data-model.md#configuration-and-context-model). Stage each result and record a pair only after confirmed delivery (depends on T003, FR-001?FR-003, SC-001, SC-003).
- [X] T006 [US1] Implement the `AsyncOpenAI` Responses adapter in `src/eshopi_agent/bot/openai_llm.py`. Use the explicit official endpoint, no redirects or retries, stateless text input, and the planned limits. Keep raw errors and credentials inside the adapter and close the client on shutdown (depends on T004, FR-001, FR-005?FR-007, SC-001, SC-004).

## Phase 4: User Story 2 - Control what leaves Telegram (P1)

**Independent test** ? Verify zero provider calls for denied updates, unsupported input,
disabled mode and `/start`.

- [X] T007 [US2] Extend `tests/test_telegram_bot.py` with mocked provider coverage for eligible text, wrong sender, group, malformed and unsupported input, oversize text, known-secret input, opt-in and disabled mode, plus exact `/start` behavior and same-chat dispatch (depends on T005, T006, FR-001, FR-004, FR-006, SC-001, SC-002).
- [X] T008 [US2] Wire [LLMSettings.enabled](data-model.md#configuration-and-context-model), [LLMSettings.api_key](data-model.md#configuration-and-context-model) and [LLMSettings.model](data-model.md#configuration-and-context-model) in `src/eshopi_agent/bot/runtime.py` and `src/eshopi_agent/bot/openai_llm.py`. Recheck private authorization and egress opt-in before generation. Preserve disabled and `/start` paths and recheck same-chat permission before replies. Keep known credentials out of requests, replies and history (depends on T007, FR-001, FR-004, FR-006, SC-001, SC-002).

## Phase 5: User Story 3 - Recover from model failures (P2)

**Independent test** ? Inject a timeout or service error then confirm fallback, continued
processing, no raw diagnostic output, and no failed turn recorded.

- [X] T009 [US3] Extend `tests/test_telegram_bot.py` and `tests/test_conversation.py` for a whole-call timeout, no replay/retry, invalid enabled settings, provider failure, recovery, cancellation, uncertain delivery, and secret, prompt and content sentinels in captured logs (depends on T008, FR-003, FR-005?FR-007, SC-003, SC-004).
- [X] T010 [US3] Implement deadline, cancellation, safe fallback and diagnostic handling in `src/eshopi_agent/bot/conversation.py` and `src/eshopi_agent/bot/runtime.py`. Enforce [GenerationRequest.deadline_seconds](data-model.md#configuration-and-context-model) around the provider call. Close resources and keep polling after generation failures (depends on T009, FR-005?FR-007, SC-003, SC-004).

## Final Phase: Documentation and verification

- [X] T011 Document disabled defaults, secure environment setup and provider retention in `README.md`, add safe blank/example settings in `.env.example`, and link to [quickstart.md](quickstart.md) (depends on T010, FR-004, FR-006, FR-007, SC-004).
- [X] T012 Run the full README quality sequence against `pyproject.toml`, `uv.lock`, and `tests/` without credentials. Verify unchanged CI, scope and security. Record actual acceptance results in [quickstart.md](quickstart.md) and retain human review before merge (depends on T011, FR-007, SC-001?SC-004).

## Dependencies and execution order

T001 and T002 establish the runtime and contract. T003 and T004 can run in parallel on separate
test files, then T005 and T006 implement those boundaries independently. Complete T007 and
T008 before testing and implementing failure behavior in T009 and T010. T011 and T012 close
the documentation and verification work. Deliver the entire scope before acceptance.
