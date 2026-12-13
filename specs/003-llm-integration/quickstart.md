# Validation Quickstart for LLM Integration

Run the [existing QA sequence](../../README.md#development-setup) from the repository root.
Tests use synthetic inputs and mocked Telegram and OpenAI calls without credentials.

| Criterion | Automated verification |
|---|---|
| SC-001 | Two authorized text turns verify the same-chat recipients, separate system instruction, and prior delivered pair. |
| SC-002 | Denied, unsupported, oversized, disabled, and `/start` inputs make no provider calls and add no history. Configured credentials are blocked in inputs and replies. |
| SC-003 | Tests verify whole-pair eviction, chat isolation, restart, and no history on failure, rejected delivery, or uncertain delivery. Repeated polled updates do not replay uncertain sends. |
| SC-004 | Tests verify the whole-call deadline, unusable replies, invalid configuration, a provider error, recovery, cancellation, and content-free diagnostics. |

## Manual LLM smoke test

Use a disposable Telegram bot, your approved OpenAI project, and synthetic messages only.
Obtain separate operator authorization to send this test conversation
to OpenAI after reviewing [provider data controls](https://developers.openai.com/api/docs/guides/your-data).
Inject settings in the launch environment through a protected mechanism. Keep credential values
out of commands, Telegram messages, screenshots, logs, and Git.

- Start with generation off and no other poller or webhook using the bot. Run
  `uv run --locked python -m eshopi_agent.telegram_bot`. In the configured user's private chat,
  verify `/start` returns `eshopi-agent is ready.` and ordinary text returns `Message received.`
- Stop the bot. Set `ESHOPI_LLM_ENABLED=true`, supply `OPENAI_API_KEY` and a project-accessible
  `OPENAI_MODEL`, and restart it. Verify the same exact `/start` reply. Send “Remember that the
  sample parcel is blue.” Ask “What color is the sample parcel?” Verify one plain-text reply
  in the same chat per message and that the second reply identifies blue.
- Restart with the same settings. Ask the follow-up without giving the color and verify
  the bot asks for context or indicates that it does not know.
- Stop the bot. Clear the model setting while leaving generation enabled and restart.
  Verify eligible text returns `I couldn't generate a reply right now.` and `/start` still works.
- Stop with Ctrl+C. Review the content-free diagnostics, record only pass or fail,
  and remove the injected settings.

### Operator-reported results

| Scenario | Result | Observed behavior |
|---|---|---|
| Conversation context | Pass | A follow-up used context from the previous exchange. |
| Restart | Pass | A follow-up after restart had no access to the prior conversation. |
| Disabled mode | Pass | The bot returned the fixed acknowledgement. |
| Invalid enabled configuration | Pass | The bot returned the fixed generation fallback. |

## Verification record

- Before implementation, the planning review mapped FR-001 through FR-007 and SC-001 through
  SC-004 to the 12 tasks. Task dependencies were ordered and each success criterion had a
  planned QA check. The requirements checklist passed all five items.
- The full README sequence passed on Windows with uv 0.13.15 and CPython 3.13.18. The locked
  install, Python version check, Ruff lint and formatting, and strict Mypy passed. Pytest
  passed all 69 tests. The existing Telegram rate-limit test emitted three SDK deprecation
  warnings about the future change in the type of `retry_after`.
- A separate mocked HTTP transport check verified response extraction, the official Responses
  endpoint, and a single request each for success, a redirect, and a service error.
- The GitHub Actions workflow is unchanged. Human review is required before merge.
- The operator completed the live Telegram and OpenAI smoke scenarios documented above.
- The full README QA sequence passed again during feature finalization with all 69 tests.
