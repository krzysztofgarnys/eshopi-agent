# Quickstart: Feature 004 Validation

Use a disposable database for the integration suite. Neither the unit tests nor the database
tests require Telegram or OpenAI credentials.

## Local validation

1. Follow the [existing QA setup](../../README.md#development-setup). Run the locked dependency,
   interpreter, Ruff, Mypy, and normal Pytest checks.
2. Install Docker with Compose. Supply a local database name, user and password to Compose through
   the protected local environment. Supply a matching `ESHOPI_DATABASE_URL` using
   `postgresql+psycopg` to Alembic and the app. Use a separate `ESHOPI_TEST_DATABASE_URL` for
   tests pointing to a dedicated disposable database and keep runtime credentials out of commands.
3. Start the local service with `docker compose --env-file .env.example up -d --wait db`.
   Use `127.0.0.1:5433` in the host-side application and test URLs. Inside the container,
   PostgreSQL uses port `5432`. Apply the schema with `uv run --locked alembic upgrade head`.
4. Run `uv run --locked pytest -m postgres` with the protected test URL. The integration fixture
   runs migrations against its fresh test database. The selected tests fail when the test URL
   is missing or the database is unavailable.
5. Stop the local test service with `docker compose --env-file .env.example stop db` when done. Restart it without
   removing its volume when checking persistence. CI uses the same pytest command against its
   own service and requires the database suite to pass.

## Acceptance walkthrough

- **SC-001**. List an empty store. Propose interval, daily and weekly reminders. List before
  each confirmation and verify zero changes. Reply directly to each preview with `/confirm`
  and verify the resulting definitions. Pause, resume and delete through the same flow.
  Restart and verify IDs and confirmed states.
- **SC-002**. Replay the original proposal and its confirmation through independent database
  sessions, after reconnect, and after deleting its task. Confirm an independently rendered
  preview of the same original delivery and verify zero re-creations. Confirm a separate
  original message with the same name and verify a separate definition.
- **SC-003**. Exercise unauthorized and non-private input, missing metadata, wrong ownership,
  mixed intents, negation, questions, malformed or conflicting schedule parameters, unknown
  targets, unknown operations, excessive calls, and a model that proposes a valid-looking
  mutation for a question. Verify zero changes to tasks, receipts or consumed approvals
  and zero provider and storage calls for denied chat input.
- **SC-004**. Force a rollback and an indeterminate commit. Verify no unproven success and
  check durable state with list. Verify normal states never imply execution or delivery.
- **SC-005**. Capture diagnostics with seeded secret, confirmation, and content sentinels.
  Check time, actor, operation, result and proposal correlation are present. Verify that
  sensitive values are absent and both QA suites pass.
- **SC-006**. Try bare assent, standalone `/confirm`, extra text, tampering, copied and
  forward-only replies, a wrong user/chat, missing preview, expired preview, and a preview
  issued before restart. Each creates zero writes and calls no model. Confirm one of two
  open previews and verify only that exact operation and target executes. Resubmit a
  consumed confirmation after a forced failure and verify that it cannot execute.

## Manual operator smoke test

**Status** Partially verified through the operator-reported results below. This walkthrough uses
real Telegram and OpenAI and is separate from automated QA.

1. Follow the [VS Code run guide](../../README.md#run-feature-004-in-visual-studio-code) with a
   test bot, database and authorized private chat. Verify that `/start` answers.
2. Ask “List my tasks.” Propose one interval, one daily and one weekly reminder using the
   [contract examples](contracts/task-management.md). Before each confirmation, list again and
   verify the proposal is absent. Reply directly to each preview with `/confirm`; verify the
   saved ID, configured state and schedule in the list.
3. Try standalone `/confirm`, a reply to an ordinary non-preview message, and a second confirmation of an
   already used preview. Verify zero changes. Ask a question or give a negated instruction,
   then list and verify the configuration is unchanged. Check invalid parameters and an
   ambiguous name with the same no-change expectation.
4. Pause, resume and delete a task by ID, confirming each preview. Restart the bot in VS Code,
   verify the remaining definitions and states persist, and verify a preview from before the
   restart cannot be confirmed. If practical, check a message from another account stays silent.
5. Record the date, configuration outcomes and any failures without credentials, task content
   or confirmation tags. Verify replies describe saved states only.

### Operator-reported results

| Check | Result |
| --- | --- |
| Start PostgreSQL in Docker | Pass. PostgreSQL was running in Docker. |
| Connect to PostgreSQL | Pass. The connection succeeded. |
| Apply Alembic migrations | Pass. Migrations completed successfully. |
| Create a reminder through Telegram and tool calling | Pass. The Telegram request created a task through the tool-calling flow. |
| Verify the task in PostgreSQL | Pass. The created task was present in PostgreSQL. |

Manual verification remains pending for `/start`, listing, all three recurrence types, pause,
resume, delete, restart persistence, and negative cases such as denial, invalid input, and
confirmation replay. The recorded row verifies persistence on creation.

### Natural-language creation limitation

Task mode interprets only the current Telegram message. If the bot asks for clarification, a
reply containing only the missing detail cannot complete the earlier request. Resend the full
instruction with the task name, reminder text, and schedule in one message. Include a time zone
for daily or weekly reminders and a weekday for weekly reminders.

## Verification record

Local automated verification completed on 2026-12-14 using uv 0.13.15 and Python 3.13.18.

| Gate | Result |
| --- | --- |
| Locked environment and Python patch check | Passed. |
| Ruff lint and formatting | Passed for source, tests and migrations. |
| Strict Mypy | Passed for source and tests. |
| Default Pytest suite | 98 passed. Telegram and OpenAI were mocked. |
| PostgreSQL integration suite | 4 passed on an isolated local PostgreSQL 18.4 server, including Alembic upgrade and schema check, repeat and concurrent mutations, restart persistence, and interrupted commits. |

Automated database tests used isolated native PostgreSQL locally. See the operator-reported
results above for the separate Docker and live Telegram creation checks.

Finalization reran the locked QA harness. Ruff, strict Mypy, 98 default tests, and 4 PostgreSQL
integration tests passed. A tracked-file credential scan found no unresolved matches.
