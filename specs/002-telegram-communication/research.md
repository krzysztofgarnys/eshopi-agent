# Research: Telegram Communication

## SDK and intake

**Decision** ? Pin `python-telegram-bot==22.8`, with no extras. Use the existing package
entry-point pattern and long polling. The published wheel supports Python 3.13 and the
base SDK requires HTTPX transitively. Verify the actual resolved lock and clean install during
implementation. [Release metadata](https://pypi.org/project/python-telegram-bot/22.8/)

Use the SDK's `Bot` context manager and `get_updates` with a positive polling timeout,
`allowed_updates=["message"]`, and an in-memory offset. Use `asyncio.run` at the entry point
and let Ctrl+C unwind the context before exit. Match `/start` explicitly and exclude other
commands from ordinary text.
[SDK Bot lifecycle and polling](https://docs.python-telegram-bot.org/en/stable/telegram.bot.html#telegram.Bot.get_updates)
? [Telegram polling API](https://core.telegram.org/bots/api#getupdates)

**Rationale** ? One foreground process meets the approved scope without a web server or a
second asyncio framework. The hosted runner will exercise mocked transport only.

## Failures and logging

**Decision** ? Classify errors around direct SDK polling calls. Fail startup on invalid or
rejected credentials. During polling, retry transient network failures with bounded local
backoff and honor provider rate-limit delays. Classify bad requests before network errors,
and exit nonzero on terminal auth or polling conflicts. Verify recovery and cleanup with
mocks. Do not retry an uncertain reply.
[SDK error hierarchy](https://docs.python-telegram-bot.org/en/stable/telegram.error.html)

**Rationale** ? Polling recovery and reply delivery have different effects. Retrying an
unverified send can produce a duplicate acknowledgment.

**Decision** ? Emit only allowlisted application log fields. Suppress raw Telegram, HTTPX,
and HTTPCore logging and tracebacks at the application entry point. Log safe categories and
correlation identifiers. Test error and provider-log paths with fake secrets and bodies.

**Rationale** ? Telegram API request URLs include the token. Exception text, debug output, and
request URLs can expose credentials, so omitting a token from application messages alone is
insufficient. [Bot API request format](https://core.telegram.org/bots/api#making-requests)

**Alternatives considered** ? Webhooks require an inbound service. The SDK's higher-level
polling runner owns the retry loop internally, including an invalid-token path that aborts
that loop before calling its error callback. A short direct SDK loop makes terminal errors
and shutdown observable at the entry point without a general retry framework.
[SDK retry-loop source](https://github.com/python-telegram-bot/python-telegram-bot/blob/v22.8/src/telegram/ext/_utils/networkloop.py)
