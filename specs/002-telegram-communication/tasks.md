# Tasks: Telegram Communication

**Inputs** ? [specification](spec.md), [plan](plan.md), [research](research.md),
[configuration model](data-model.md), [interaction contract](contracts/telegram.md),
and [quickstart](quickstart.md).

**Prerequisite** ? Human approval of the specification and plan. Automated evidence is recorded in the [quickstart](quickstart.md#verification-record).

## Format

Use sequential IDs. Story tasks have a story label. [P] marks work on independent files.

## Phase 1: Setup (Shared Infrastructure)

- [X] T001 Pin `python-telegram-bot==22.8` without extras in `pyproject.toml`, generate `uv.lock`, and verify the existing Python 3.13 locked harness. Do not add services or modify the CI workflow (FR-001, FR-008, SC-004).

## Phase 2: Foundational (Blocking Prerequisites)

- [X] T002 Write mocked configuration and log-safety tests in `tests/test_telegram_bot.py` for blank or malformed settings, no network on invalid configuration, and leaked-token and message-body sentinels in provider diagnostics (depends on T001, FR-005, FR-007, SC-003).
- [X] T003 Add environment validation and configure allowlisted diagnostics before any provider activity in `src/eshopi_agent/bot/runtime.py`. Implement [BotSettings.token](data-model.md#configuration-and-event-model-telegram-communication) and [BotSettings.authorized_user_id](data-model.md#configuration-and-event-model-telegram-communication) as defined. Suppress raw Telegram, HTTPX and HTTPCore logging and tracebacks (depends on T002, FR-005, FR-007, SC-003).

## Phase 3: User Story 1 - Confirm private communication (P1)

**Independent test** ? A mocked authorized private session produces the three expected replies.

- [X] T004 [P] [US1] Write pure-policy tests for positive identity and channel results and the fixed responses in `tests/test_communication.py`, including denied identity and scope (depends on T003, FR-002, FR-003, SC-001, SC-002).
- [X] T005 [US1] Implement numeric authorization and deterministic responses in `src/eshopi_agent/bot/communication.py` with no Telegram SDK imports. Enforce [IncomingUpdate.sender_id](data-model.md#configuration-and-event-model-telegram-communication) and [IncomingUpdate.is_private](data-model.md#configuration-and-event-model-telegram-communication) before evaluating the response (depends on T004, FR-002, FR-003, SC-001, SC-002).
- [X] T006 [P] [US1] In `tests/test_telegram_bot.py`, test the [interaction contract](contracts/telegram.md) with mocked SDK updates and replies. Cover authorized `/start` and ordinary text, no content echo, wrong sender, non-private chat, missing sender/chat/target, edited and non-text messages, empty text, and unknown commands (depends on T003, FR-001?FR-004, SC-001, SC-002).
- [X] T007 [US1] Translate and dispatch new updates in `src/eshopi_agent/bot/runtime.py`. Implement [IncomingUpdate.sender_id](data-model.md#configuration-and-event-model-telegram-communication), [IncomingUpdate.is_private](data-model.md#configuration-and-event-model-telegram-communication), [IncomingUpdate.kind](data-model.md#configuration-and-event-model-telegram-communication) and [IncomingUpdate.reply_target](data-model.md#configuration-and-event-model-telegram-communication). Route sends through a final same-chat check, use the pure policy, and make the contract tests pass (depends on T005, T006, FR-001?FR-004, SC-001, SC-002).

## Phase 4: User Story 2 - Enforce the private access boundary (P1)

**Independent test** ? Run the denied and unsupported update matrix with mocked transport and
assert zero outbound calls.

- [X] T008 [US2] Complete and run the denied-update checks in `tests/test_telegram_bot.py`. Verify denied or malformed updates never invoke the response policy, replies cannot be redirected, and safe decision and result logs share an identifier. Add the corresponding [IncomingUpdate.correlation_id](data-model.md#configuration-and-event-model-telegram-communication) handling in `src/eshopi_agent/bot/runtime.py` (depends on T007, FR-002, FR-004, FR-007, SC-002, SC-003).

## Phase 5: User Story 3 - Operate and diagnose the bot (P2)

**Independent test** ? Mock startup, polling, error and shutdown events without a token or
network access.

- [X] T009 [US3] Extend `tests/test_telegram_bot.py` to cover valid startup, rejected token, terminal polling failures, transient recovery, rate-limit delay, offset advancement, duplicate updates in a single session, uncertain reply without resend, cancellation and closed resources. Verify sanitized logs even when fake errors contain tokens or message bodies (depends on T008, FR-005?FR-008, SC-003, SC-004).
- [X] T010 [US3] Implement the `Bot` context manager, message-only long polling, terminal exit, bounded local backoff and graceful Ctrl+C in `src/eshopi_agent/bot/runtime.py`. Implement [PollingState.next_offset](data-model.md#configuration-and-event-model-telegram-communication), ignore already handled IDs, and leave uncertain replies for operator review without replay (depends on T009, FR-001, FR-005?FR-007, SC-003).

## Final Phase: Polish and Cross-Cutting Concerns

- [X] T011 Document startup, stop, safe environment injection, and the manual validation link in `README.md`. Add blank settings only to `.env.example` (depends on T010, FR-005, FR-007, FR-008).
- [X] T012 Run the full README quality sequence against `pyproject.toml`, `uv.lock`, and `tests/` without credentials. Verify the SDK pin, no network in mocked tests, secret-free logs, and unchanged CI. Record actual automated evidence with the [quickstart](quickstart.md) (depends on T010, T011, FR-007, FR-008, SC-001?SC-004).
- [ ] T013 Run the operator-authorized real-bot smoke test in [quickstart.md](quickstart.md) and record results separately. Leave unrun live scenarios pending and preserve human review before merge (depends on T011, T012, FR-008, SC-004).

## Dependencies & Execution Order

Setup and validation T001?T003 precede feature work. T004 and T006 can be drafted independently
after T003 in their separate test files. T005 follows T004, and T007 follows both T005 and T006.
Complete authorization audit behavior in T008 before lifecycle work T009?T010. Documentation and
validation follow. Do not start a live smoke test until the operator supplies a disposable bot
and explicitly authorizes the run.

## Implementation Strategy

First deliver fixed responses and the shared private authorization gate, then add lifecycle
behavior and its failure tests. The feature is accepted only with the full set of automated
and manual evidence. Local QA passed. T013 remains pending until the real-bot smoke test is performed.
