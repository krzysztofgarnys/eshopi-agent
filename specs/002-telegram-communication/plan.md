# Implementation Plan: Telegram Communication

**Branch**: `002-telegram-communication` | **Date**: 2026-12-13 | **Spec**: [spec.md](spec.md)

## Summary

Add one Telegram long-polling process to the existing package. Translate Telegram metadata at
the adapter boundary. Apply the private-chat authorization and fixed response policy in pure
Python before sending through the adapter.

## Technical Context

| Area | Decision |
|---|---|
| Runtime | Existing CPython 3.13.18 and uv 0.13.15. Pin `python-telegram-bot==22.8` with no extras and update `uv.lock`. |
| Configuration | Read `TELEGRAM_BOT_TOKEN` and `TELEGRAM_AUTHORIZED_USER_ID` from the process environment. Validate before starting polling. |
| Storage | None. No task state, conversation storage, or database. |
| Platforms | Windows local development and Ubuntu CI via the existing harness. |
| Testing | Pure-policy tests and mocked adapter and lifecycle tests with the existing pytest setup and standard-library mocks. Manual real-bot verification stays outside CI. |
| Constraints | One process and bot, long polling, fixed replies, sanitized logs, no new services or deployment stack. |

## Constitution Check

| Principles | Before research | After design |
|---|---|---|
| I?II | Pass | A small pure policy module and one transport module with no framework abstractions. |
| III?IV | Pass | Requirements and acceptance precede implementation. Automated tests cover success, denials, lifecycle, failures, and log safety. |
| V?VI | Pass | Credentials remain outside messages and logs. A configured identity plus private chat gates every send. |
| VII?VIII | Pass | No persisted jobs. Trace lifecycle and update decisions with safe fields, and avoid replay after an uncertain send. |
| IX?X | Pass | Document operation and tests with the feature and retain human approval before implementation and merge. |

No constitution violations identified. Resolve any violation before merging.

## Project Structure

### Documentation (this feature)

[Specification](spec.md), [research](research.md), [configuration model](data-model.md),
[Telegram contract](contracts/telegram.md), [quickstart](quickstart.md), and [tasks](tasks.md).

### Source Code (repository root)

| Path | Responsibility |
|---|---|
| `src/eshopi_agent/communication.py` | Transport-independent numeric identity and private-channel policy, message classification, and fixed responses. |
| `src/eshopi_agent/telegram_bot.py` | Validate environment settings, translate updates, gate dispatch and recheck same-chat destination before send, manage polling lifecycle, and emit safe diagnostics. |
| `tests/test_communication.py` | Test authorization and deterministic responses without Telegram types. |
| `tests/test_telegram_bot.py` | Mock updates, replies, polling, error callbacks, and the shutdown lifecycle. |
| `pyproject.toml`, `uv.lock`, `.env.example`, `README.md` | Pin dependency, record lock, describe blank settings, and document operation and smoke testing. |

Use `uv run --locked python -m eshopi_agent.telegram_bot` as the planned entry point. Keep SDK
types and exceptions inside the adapter. Use the SDK's `Bot` context manager and a small
sequential `get_updates` loop with an in-memory offset and message-only intake. Handle
`/start` before ordinary text. Route every send through one checked path. Use Ctrl+C to
stop cleanly on both platforms.

### Verification strategy

1. **SC-001?002** ? Exercise the authorized and denied message matrix with a mocked reply call.
2. **SC-003** ? Mock configuration, rejected token, stop paths, transient polling recovery, and
   ambiguous send failure. Assert safe error categories and no secret or message-body leakage.
3. **SC-004** ? Run the existing README quality sequence unchanged. Confirm the lock and API
   compatibility on supported platforms during implementation. Run the separate live quickstart
   only with an operator-provided test bot and account.

## Complexity Tracking

No exceptions. No webhook server, database, additional production dependency beyond the
Telegram SDK, or change to the CI workflow is planned.
