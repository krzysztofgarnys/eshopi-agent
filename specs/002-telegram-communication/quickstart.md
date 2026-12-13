# Telegram Communication Validation

Run this guide after implementing the [plan](plan.md). Use the existing [README harness
commands](../../README.md#development-setup) first. Automated tests use mocked Telegram I/O
and never require a token or a live bot.

## Manual smoke test

1. Use a disposable Telegram bot and a user account whose numeric ID you know. Obtain the bot
   credential through your approved secure onboarding process. Inject `TELEGRAM_BOT_TOKEN`
   and `TELEGRAM_AUTHORIZED_USER_ID` into the launch environment through a protected local
   mechanism. Keep values out of command history, screenshots, chat, terminal logs, and Git.
   Confirm no other poller or webhook uses the test bot.
2. Run `uv run --locked python -m eshopi_agent.telegram_bot`. In the configured user's private
   chat, send `/start` and two distinct text messages. Compare the three replies to the
   [interaction contract](contracts/telegram.md).
3. From another account, send a private message and confirm silence. Also verify the bot does
   not reply to a group command if the test account and bot can access a disposable group.
   Automated tests verify that rejected group updates reach the application's deny path.
4. Stop with Ctrl+C. Confirm shutdown completes, the connection closes, and the process can
   restart. Check the sanitized diagnostics and record outcomes without secrets. Remove the
   injected settings from the launch environment after testing.

Record mocked and live evidence separately. If a live test bot or second account is unavailable,
record the affected manual acceptance checks as pending.

## Verification record

- Local QA passed with CPython 3.13.18, uv 0.13.15, and python-telegram-bot 22.8:
  locked setup, interpreter check, lint, formatting, strict typing, and 33 passing tests.
- Automated tests used mocked Telegram interactions. They verified fixed replies, private-chat
  authorization, sanitized diagnostics, polling recovery, bounded delays, and resource cleanup.
- The SDK emitted a deprecation warning about the type of its rate-limit delay. The adapter
  supports both the numeric and duration forms.
- The real-bot smoke test is pending. No live Telegram account or credential was used.
