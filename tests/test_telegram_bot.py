import asyncio
import logging
from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from telegram import Bot, Chat, Message, Update, User
from telegram.error import (
    BadRequest,
    Conflict,
    InvalidToken,
    NetworkError,
    RetryAfter,
    TimedOut,
)

from eshopi_agent import telegram_bot

FAKE_TOKEN = "123:dummy-token-for-tests"
PRIVATE_BODY = "private-message-sentinel"
ACTOR = 42


@pytest.fixture(autouse=True)
def block_real_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        Bot, "initialize", AsyncMock(side_effect=AssertionError("real API call"))
    )


def set_config(monkeypatch: pytest.MonkeyPatch, token: str, user_id: str) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", token)
    monkeypatch.setenv("TELEGRAM_AUTHORIZED_USER_ID", user_id)
    monkeypatch.setattr(logging.getLogger(), "handlers", [])


def mock_bot(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    bot = MagicMock(spec=Bot)
    bot.__aenter__.return_value = bot
    monkeypatch.setattr(telegram_bot, "Bot", MagicMock(return_value=bot))
    return bot


@pytest.mark.parametrize(
    ("token", "user_id"),
    [
        ("", "42"),
        ("bad", "42"),
        (FAKE_TOKEN, ""),
        (FAKE_TOKEN, "-1"),
        (FAKE_TOKEN, "??"),
    ],
)
def test_invalid_config_never_opens_bot(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    token: str,
    user_id: str,
) -> None:
    set_config(monkeypatch, token, user_id)
    mocked_constructor = MagicMock()
    monkeypatch.setattr(telegram_bot, "Bot", mocked_constructor)
    assert telegram_bot.main() == 2
    mocked_constructor.assert_not_called()
    diagnostic = capsys.readouterr().err
    assert "invalid_configuration" in diagnostic
    assert FAKE_TOKEN not in diagnostic


def test_provider_diagnostics_are_suppressed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    set_config(monkeypatch, FAKE_TOKEN, "42")
    telegram_bot.configure_logging()
    for logger in ("telegram.ext", "httpx", "httpcore"):
        logging.getLogger(logger).error("request %s: %s", FAKE_TOKEN, PRIVATE_BODY)
    telegram_bot.LOG.info("safe_lifecycle_event")
    diagnostic = capsys.readouterr().err
    assert "safe_lifecycle_event" in diagnostic
    assert FAKE_TOKEN not in diagnostic and PRIVATE_BODY not in diagnostic


def update(
    number: int,
    text: str | None,
    *,
    sender_id: int | None = ACTOR,
    chat_type: str = "private",
    chat_id: int | None = ACTOR,
    edited: bool = False,
) -> Update:
    sender = User(sender_id, "Test user", False) if sender_id is not None else None
    message = Message(
        number,
        datetime.now(UTC),
        Chat(chat_id, chat_type) if chat_id is not None else cast(Chat, None),
        from_user=sender,
        text=text,
    )
    return (
        Update(number, edited_message=message)
        if edited
        else Update(number, message=message)
    )


def test_authorized_private_replies(monkeypatch: pytest.MonkeyPatch) -> None:
    bot = mock_bot(monkeypatch)

    async def conversation() -> None:
        for i, text in enumerate(("/start", PRIVATE_BODY, "other text"), start=1):
            await telegram_bot.handle_update(bot, update(i, text), ACTOR)

    asyncio.run(conversation())
    assert [call.kwargs for call in bot.send_message.await_args_list] == [
        {"chat_id": ACTOR, "text": "eshopi-agent is ready."},
        {"chat_id": ACTOR, "text": "Message received."},
        {"chat_id": ACTOR, "text": "Message received."},
    ]


@pytest.mark.parametrize(
    "incoming",
    [
        update(1, "/start", sender_id=99),
        update(2, PRIVATE_BODY, sender_id=None),
        update(3, PRIVATE_BODY, chat_type="group", chat_id=-5),
        update(4, PRIVATE_BODY, chat_id=0),
        update(5, PRIVATE_BODY, edited=True),
        update(6, None),
        update(7, "   "),
        update(8, "/unknown"),
        Update(9),
        update(10, PRIVATE_BODY, chat_id=None),
        update(11, PRIVATE_BODY, sender_id=cast(int, PRIVATE_BODY)),
        update(12, PRIVATE_BODY, chat_id=cast(int, PRIVATE_BODY)),
    ],
)
def test_denied_and_unsupported_updates_are_silent(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, incoming: Update
) -> None:
    bot = mock_bot(monkeypatch)
    response_policy = MagicMock(
        side_effect=AssertionError("unexpected policy invocation")
    )
    monkeypatch.setattr(telegram_bot, "reply_for", response_policy)
    caplog.set_level(logging.INFO, logger=telegram_bot.LOG.name)
    asyncio.run(telegram_bot.handle_update(bot, incoming, ACTOR))
    bot.send_message.assert_not_awaited()
    response_policy.assert_not_called()
    assert f"update={incoming.update_id}" in caplog.text
    assert PRIVATE_BODY not in caplog.text


def test_rechecks_authorization_and_correlates_outcomes(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    bot = mock_bot(monkeypatch)
    monkeypatch.setattr(
        telegram_bot, "is_authorized", MagicMock(side_effect=[True, False])
    )
    caplog.set_level(logging.INFO, logger=telegram_bot.LOG.name)
    asyncio.run(telegram_bot.handle_update(bot, update(17, PRIVATE_BODY), ACTOR))
    bot.send_message.assert_not_awaited()
    assert "update=17 actor=42 operation=authorize result=allowed" in caplog.text
    assert "update=17 actor=42 operation=reply result=denied" in caplog.text
    assert PRIVATE_BODY not in caplog.text


def test_unknown_send_outcome_is_not_replayed(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    bot = mock_bot(monkeypatch)
    bot.send_message.side_effect = TimedOut(f"{FAKE_TOKEN} {PRIVATE_BODY}")
    bot.get_updates.side_effect = [
        (update(53, PRIVATE_BODY),),
        (update(53, PRIVATE_BODY), update(54, "next")),
        Conflict(f"{FAKE_TOKEN} {PRIVATE_BODY}"),
    ]
    assert (
        asyncio.run(telegram_bot.run(telegram_bot.BotSettings(FAKE_TOKEN, ACTOR))) == 1
    )
    assert [call.kwargs["offset"] for call in bot.get_updates.await_args_list] == [
        None,
        54,
        55,
    ]
    assert all(
        call.kwargs["allowed_updates"] == ["message"]
        for call in bot.get_updates.await_args_list
    )
    assert bot.send_message.await_count == 2
    assert "update=53 actor=42 operation=reply result=uncertain" in caplog.text
    assert FAKE_TOKEN not in caplog.text and PRIVATE_BODY not in caplog.text
    bot.__aexit__.assert_awaited_once()


@pytest.mark.parametrize("error", [InvalidToken(FAKE_TOKEN), BadRequest(PRIVATE_BODY)])
def test_startup_error_is_terminal_and_safe(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error: Exception,
) -> None:
    set_config(monkeypatch, FAKE_TOKEN, "42")
    bot = mock_bot(monkeypatch)
    bot.__aenter__.side_effect = error
    assert telegram_bot.main() == 1
    bot.get_updates.assert_not_awaited()
    diagnostic = capsys.readouterr().err
    assert "operation=startup result=terminal" in diagnostic
    assert FAKE_TOKEN not in diagnostic and PRIVATE_BODY not in diagnostic


def test_polling_recovers_then_stops_on_bad_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bot = mock_bot(monkeypatch)
    delay = AsyncMock()
    monkeypatch.setattr(telegram_bot, "sleep", delay)
    bot.get_updates.side_effect = [
        NetworkError(FAKE_TOKEN),
        RetryAfter(12),
        (update(5, PRIVATE_BODY),),
        BadRequest(PRIVATE_BODY),
    ]
    assert (
        asyncio.run(telegram_bot.run(telegram_bot.BotSettings(FAKE_TOKEN, ACTOR))) == 1
    )
    assert [call.args[0] for call in delay.await_args_list] == [1, 12]
    assert bot.get_updates.await_args.kwargs["offset"] == 6
    bot.send_message.assert_awaited_once()
    bot.__aexit__.assert_awaited_once()


def test_shutdown_cancels_poll_and_closes_bot(monkeypatch: pytest.MonkeyPatch) -> None:
    bot = mock_bot(monkeypatch)

    async def exercise_shutdown() -> None:
        polling = asyncio.Event()
        stopped = asyncio.Event()

        async def wait_for_update(**kwargs: object) -> tuple[Update, ...]:
            polling.set()
            await stopped.wait()
            return ()

        bot.get_updates.side_effect = wait_for_update
        task = asyncio.create_task(
            telegram_bot.run(telegram_bot.BotSettings(FAKE_TOKEN, ACTOR))
        )
        await asyncio.wait_for(polling.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(exercise_shutdown())
    bot.__aexit__.assert_awaited_once()


def test_transient_backoff_is_capped_and_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    bot = mock_bot(monkeypatch)
    delay = AsyncMock()
    monkeypatch.setattr(telegram_bot, "sleep", delay)
    bot.get_updates.side_effect = [
        *[NetworkError("temporary") for _ in range(7)],
        (),
        NetworkError("temporary"),
        InvalidToken(FAKE_TOKEN),
    ]

    assert (
        asyncio.run(telegram_bot.run(telegram_bot.BotSettings(FAKE_TOKEN, ACTOR))) == 1
    )
    assert [call.args[0] for call in delay.await_args_list] == [
        1,
        2,
        4,
        8,
        16,
        30,
        30,
        1,
    ]
    bot.send_message.assert_not_awaited()
    bot.__aexit__.assert_awaited_once()
