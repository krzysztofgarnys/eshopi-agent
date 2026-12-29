import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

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

from eshopi_agent.bot import runtime as telegram_bot
from eshopi_agent.bot.conversation import FALLBACK, TOO_LONG, Conversation, LLMSettings
from eshopi_agent.bot.task_management import BAD_CONFIRMATION, TaskManagement
from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.shared.tasks import (
    Change,
    Definition,
    DeliveryState,
    EmailAccountListing,
    EmailAccountView,
    EmailMonitorView,
    EmailTarget,
    Frequency,
    Outcome,
    OutcomeKind,
    ReminderScope,
    Schedule,
    State,
    Task,
    TaskStore,
)
from eshopi_agent.shared.text_generation import (
    FunctionProposal,
    FunctionProposer,
    GenerationFailure,
    GenerationRequest,
    TextGenerator,
    TextMessage,
)

FAKE_TOKEN = "123:dummy-token-for-tests"
PRIVATE_BODY = "private-message-sentinel"
ACTOR = 42
TEST_API_KEY = "test-api-key-for-telegram-tests"
TEST_SYSTEM_PROMPT = "system-test-instruction-sentinel"
ENABLED_LLM = LLMSettings(True, TEST_API_KEY, "test-model", TEST_SYSTEM_PROMPT)


def mock_conversation(
    settings: LLMSettings = ENABLED_LLM,
) -> tuple[AsyncMock, Conversation]:
    provider = AsyncMock(spec=TextGenerator)
    provider.generate.return_value = "mocked answer"
    return provider, Conversation(settings, FAKE_TOKEN, cast(TextGenerator, provider))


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
    for logger in (
        "telegram.ext",
        "openai",
        "httpx",
        "httpcore",
        "httpx2",
        "httpcore2",
    ):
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
    reply_to: Message | None = None,
) -> Update:
    sender = User(sender_id, "Test user", False) if sender_id is not None else None
    message = Message(
        number,
        datetime.now(UTC),
        Chat(chat_id, chat_type) if chat_id is not None else cast(Chat, None),
        from_user=sender,
        text=text,
        reply_to_message=reply_to,
    )
    return (
        Update(number, edited_message=message)
        if edited
        else Update(number, message=message)
    )


def test_task_mode_exact_confirmation_and_all_operations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bot = mock_bot(monkeypatch)
    bot_id = 123
    provider = AsyncMock(spec=FunctionProposer)
    store = AsyncMock(spec=TaskStore)
    task = Task(
        uuid4(),
        Definition("Stock", "Count", Schedule(Frequency.INTERVAL, 120)),
        State.ENABLED,
    )
    store.has_receipt.return_value = False
    store.create.return_value = Outcome(OutcomeKind.CREATED, task.id, task.state)
    store.list.return_value = (task,)
    store.resolve.return_value = task
    store.change.side_effect = [
        Outcome(OutcomeKind.UPDATED, task.id, State.PAUSED),
        Outcome(OutcomeKind.UPDATED, task.id, State.ENABLED),
        Outcome(OutcomeKind.DELETED, task.id),
    ]
    mode = telegram_bot.TaskMode(
        bot_id,
        TaskManagement(
            ACTOR,
            bot_id,
            cast(FunctionProposer, provider),
            cast(TaskStore, store),
            (),
        ),
    )

    async def send(incoming: Update) -> str:
        await telegram_bot.handle_update(bot, incoming, ACTOR, task_mode=mode)
        return str(bot.send_message.await_args.kwargs["text"])

    def original(n: int, text: str, author: int = bot_id) -> Message:
        return Message(
            n,
            datetime.now(UTC),
            Chat(ACTOR, "private"),
            from_user=User(author, "Test", author == bot_id),
            text=text,
        )

    async def scenario() -> None:
        assert await send(update(1, "/start")) == "eshopi-agent is ready."
        await telegram_bot.handle_update(
            bot, update(2, "List", sender_id=9), ACTOR, task_mode=mode
        )
        provider.propose.assert_not_awaited()
        assert await send(update(3, "/confirm")) == BAD_CONFIRMATION
        provider.propose.assert_not_awaited()
        provider.propose.return_value = FunctionProposal(
            "create_task",
            json.dumps(
                {
                    "name": "Stock",
                    "reminder_text": "Count",
                    "frequency": "interval",
                    "interval_value": 2,
                    "interval_unit": "hours",
                    "weekday": None,
                    "local_time": None,
                    "time_zone": None,
                }
            ),
        )
        preview = await send(update(4, "Create Stock every two hours"))
        assert "Authorize recurring Telegram reminders" in preview
        store.create.assert_not_awaited()
        assert (
            await send(update(5, "/confirm", reply_to=original(40, preview, ACTOR)))
            == BAD_CONFIRMATION
        )
        assert (
            await send(update(6, "/confirm", reply_to=original(40, preview + " ")))
            == BAD_CONFIRMATION
        )
        assert (
            await send(update(7, "/confirm", reply_to=original(40, preview)))
        ).startswith("Saved:")
        assert (
            await send(update(8, "/confirm", reply_to=original(40, preview)))
            == BAD_CONFIRMATION
        )
        provider.propose.assert_awaited_once()
        store.create.assert_awaited_once()
        assert store.create.await_args.kwargs["scope"] == ReminderScope(
            ACTOR, bot_id, ACTOR
        )
        provider.propose.return_value = FunctionProposal("list_tasks", "{}")
        assert "Stock" in await send(update(9, "List tasks"))
        store.list.assert_awaited_once_with(ACTOR)
        for n, change in enumerate(Change, start=10):
            provider.propose.return_value = FunctionProposal(
                change.value, '{"selector":"Stock"}'
            )
            preview = await send(update(n, f"{change.name} task Stock"))
            assert str(task.id) in preview
            resolves = store.resolve.await_count
            store.resolve.return_value = Outcome(OutcomeKind.AMBIGUOUS)
            text = await send(
                update(n + 50, "/confirm", reply_to=original(n + 100, preview))
            )
            assert store.resolve.await_count == resolves
            assert text.startswith(
                "Deleted:" if change == Change.DELETE else "Updated:"
            )
            assert store.change.await_args.args[2:] == (task.id, change)
            if change == Change.RESUME:
                assert "Authorize recurring Telegram reminders" in preview
                assert "Reminder: Count" in preview
                assert store.change.await_args.kwargs["scope"] == ReminderScope(
                    ACTOR, bot_id, ACTOR
                )
            else:
                assert "Authorize recurring Telegram reminders" not in preview
            store.resolve.return_value = task
        assert provider.propose.await_count == 5
        assert store.change.await_count == 3
        provider.propose.return_value = FunctionProposal("list_tasks", "{}")
        sends = bot.send_message.await_count
        bot.send_message.side_effect = TimedOut
        await telegram_bot.handle_update(
            bot, update(90, "List tasks"), ACTOR, task_mode=mode
        )
        assert bot.send_message.await_count == sends + 1

    asyncio.run(scenario())


def test_list_tasks_sends_all_groups_and_complete_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bot = mock_bot(monkeypatch)
    provider = AsyncMock(spec=FunctionProposer)
    provider.propose.return_value = FunctionProposal("list_tasks", "{}")
    store = AsyncMock(spec=TaskStore)
    schedule = Schedule(Frequency.INTERVAL, 5)
    reminders = tuple(
        Task(
            uuid4(),
            Definition("Stock", "📦" * 400, schedule),
            State.PAUSED if index == 0 else State.ENABLED,
            DeliveryState.UNAUTHORIZED if index == 0 else DeliveryState.AUTHORIZED,
        )
        for index in range(10)
    )
    monitor = Task(
        uuid4(),
        Definition("Shop watch", "", schedule, EmailTarget(uuid4(), "shop", 1)),
        State.ENABLED,
        DeliveryState.HELD,
        hold_reason="email_credentials",
    )
    store.list.return_value = (monitor, *reminders)
    mode = telegram_bot.TaskMode(
        123,
        TaskManagement(
            ACTOR, 123, cast(FunctionProposer, provider), cast(TaskStore, store), ()
        ),
    )

    asyncio.run(
        telegram_bot.handle_update(bot, update(1, "List tasks"), ACTOR, task_mode=mode)
    )

    store.list.assert_awaited_once_with(ACTOR)
    store.has_receipt.assert_not_awaited()
    chunks = [call.kwargs["text"] for call in bot.send_message.await_args_list]
    assert len(chunks) > 1
    for call in bot.send_message.await_args_list:
        assert call.kwargs["chat_id"] == ACTOR
        assert len(call.kwargs["text"].encode("utf-16-le")) // 2 <= 4096
    listing = "\n".join(chunks)
    assert listing.count("Name: Stock\n") == len(reminders)
    for task in reminders:
        entry = f"Name: Stock\nID: {task.id}\nSchedule: Every 5 min\n"
        assert sum(entry in chunk for chunk in chunks) == 1
    assert (
        f"ID: {reminders[0].id}\nSchedule: Every 5 min\nStatus: paused\nDelivery: unauthorized"
        in listing
    )
    assert listing.index(f"ID: {monitor.id}") > max(
        listing.index(f"ID: {task.id}") for task in reminders
    )
    assert "Email monitors\n\nName: Shop watch" in listing
    assert "Delivery: held for review" in listing
    assert "List tasks after" not in listing


@pytest.mark.parametrize("request_text", ["List email accounts", "Pokaż konta e-mail"])
def test_email_account_inventory_is_read_only_and_splits_replies(
    monkeypatch: pytest.MonkeyPatch, request_text: str
) -> None:
    bot = mock_bot(monkeypatch)
    provider = AsyncMock(spec=FunctionProposer)
    provider.propose.return_value = FunctionProposal("list_email_accounts", "{}")
    store = AsyncMock(spec=PostgresTaskStore)
    monitor = EmailMonitorView(
        "Shop monitor",
        Schedule(Frequency.INTERVAL, 15),
        State.ENABLED,
        True,
        DeliveryState.UNAUTHORIZED,
        True,
    )
    filler = tuple(
        EmailAccountView(f"extra-{number}", "a" * 200 + ".test", 993, True, ())
        for number in range(25)
    )
    store.list_email_accounts.return_value = EmailAccountListing(
        (
            EmailAccountView("shop", "imap.example.test", 1993, True, (monitor,)),
            *filler,
            EmailAccountView("unused", "disabled.example.test", 993, False, ()),
        )
    )
    mode = telegram_bot.TaskMode(
        123,
        TaskManagement(
            ACTOR, 123, cast(FunctionProposer, provider), cast(TaskStore, store), ()
        ),
    )

    async def scenario() -> None:
        await telegram_bot.handle_update(
            bot, update(1, request_text, sender_id=9), ACTOR, task_mode=mode
        )
        bot.send_message.assert_not_awaited()
        provider.propose.assert_not_awaited()
        await telegram_bot.handle_update(
            bot, update(2, request_text), ACTOR, task_mode=mode
        )

    asyncio.run(scenario())
    store.list_email_accounts.assert_awaited_once_with(ReminderScope(ACTOR, 123, ACTOR))
    for call in bot.send_message.await_args_list:
        assert call.kwargs["chat_id"] == ACTOR
        assert len(call.kwargs["text"].encode("utf-16-le")) // 2 <= 4096
    assert bot.send_message.await_count > 1
    listing = "\n".join(
        call.kwargs["text"] for call in bot.send_message.await_args_list
    )
    assert "shop · imap.example.test:1993 · enabled" in listing
    assert "Shop monitor · Every 15 min · enabled" in listing
    assert "AI classification: on · Delivery: Reauthorization required" in listing
    assert (
        "unused · disabled.example.test:993 · disabled\nNo monitoring tasks." in listing
    )
    assert all(f"{account.alias} ·" in listing for account in filler)
    assert "/confirm" not in listing
    store.has_receipt.assert_not_awaited()
    store.create.assert_not_awaited()
    store.change.assert_not_awaited()
    store.set_classification.assert_not_awaited()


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


@pytest.mark.parametrize(
    ("incoming", "reply"),
    [
        (update(1, PRIVATE_BODY, sender_id=99), None),
        (update(2, PRIVATE_BODY, chat_type="group"), None),
        (update(3, PRIVATE_BODY, chat_id=None), None),
        (update(4, None), None),
        (update(5, "/other"), None),
        (update(6, "/start"), "eshopi-agent is ready."),
        (update(7, "x" * 2001), TOO_LONG),
        (update(8, FAKE_TOKEN), FALLBACK),
        (update(9, TEST_API_KEY), FALLBACK),
    ],
)
def test_llm_gate_excludes_ineligible_inputs(
    monkeypatch: pytest.MonkeyPatch, incoming: Update, reply: str | None
) -> None:
    bot = mock_bot(monkeypatch)
    provider, conversation = mock_conversation()
    asyncio.run(telegram_bot.handle_update(bot, incoming, ACTOR, conversation))
    provider.generate.assert_not_awaited()
    if reply is None:
        bot.send_message.assert_not_awaited()
    else:
        bot.send_message.assert_awaited_once_with(chat_id=ACTOR, text=reply)

    asyncio.run(
        telegram_bot.handle_update(bot, update(10, "new text"), ACTOR, conversation)
    )
    assert provider.generate.await_args.args[0].messages == (
        TextMessage("user", "new text"),
    )


@pytest.mark.parametrize("flag", [None, "false", "invalid", "1"])
def test_llm_requires_explicit_opt_in(
    monkeypatch: pytest.MonkeyPatch, flag: str | None
) -> None:
    bot = mock_bot(monkeypatch)
    env = {"OPENAI_API_KEY": TEST_API_KEY, "OPENAI_MODEL": "test-model"}
    if flag is not None:
        env["ESHOPI_LLM_ENABLED"] = flag
    provider, conversation = mock_conversation(LLMSettings.from_env(env))
    asyncio.run(
        telegram_bot.handle_update(bot, update(1, PRIVATE_BODY), ACTOR, conversation)
    )
    bot.send_message.assert_awaited_once_with(chat_id=ACTOR, text="Message received.")
    provider.generate.assert_not_awaited()


def test_llm_replies_in_same_chat_with_delivered_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bot = mock_bot(monkeypatch)
    provider, conversation = mock_conversation()
    provider.generate.side_effect = ["*first reply*", "second reply"]

    async def run() -> None:
        await telegram_bot.handle_update(
            bot, update(1, "first", chat_id=77), ACTOR, conversation
        )
        await telegram_bot.handle_update(
            bot, update(2, "follow-up", chat_id=77), ACTOR, conversation
        )

    asyncio.run(run())
    assert [
        (call.kwargs["chat_id"], call.kwargs["text"])
        for call in bot.send_message.await_args_list
    ] == [
        (77, "*first reply*"),
        (77, "second reply"),
    ]
    assert all(
        call.kwargs["link_preview_options"].is_disabled
        and call.kwargs.get("parse_mode") is None
        for call in bot.send_message.await_args_list
    )
    assert provider.generate.await_count == 2
    request = provider.generate.await_args.args[0]
    assert request.system_prompt == TEST_SYSTEM_PROMPT
    assert request.messages == (
        TextMessage("user", "first"),
        TextMessage("assistant", "*first reply*"),
        TextMessage("user", "follow-up"),
    )


def test_llm_rechecks_authorization_before_egress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bot = mock_bot(monkeypatch)
    provider, conversation = mock_conversation()
    monkeypatch.setattr(
        telegram_bot, "is_authorized", MagicMock(side_effect=[True, False])
    )
    asyncio.run(
        telegram_bot.handle_update(bot, update(1, PRIVATE_BODY), ACTOR, conversation)
    )
    provider.generate.assert_not_awaited()
    bot.send_message.assert_not_awaited()


@pytest.mark.parametrize("secret", [FAKE_TOKEN, TEST_API_KEY])
def test_llm_never_relays_or_retains_known_secrets(
    monkeypatch: pytest.MonkeyPatch, secret: str
) -> None:
    bot = mock_bot(monkeypatch)
    provider, conversation = mock_conversation()
    provider.generate.side_effect = ["x" * 2000 + secret, "safe output"]

    async def run() -> None:
        await telegram_bot.handle_update(
            bot, update(1, PRIVATE_BODY), ACTOR, conversation
        )
        await telegram_bot.handle_update(bot, update(2, "next"), ACTOR, conversation)

    asyncio.run(run())
    assert [call.kwargs["text"] for call in bot.send_message.await_args_list] == [
        FALLBACK,
        "safe output",
    ]
    assert provider.generate.await_args.args[0].messages == (
        TextMessage("user", "next"),
    )


def test_polling_recovers_from_generation_and_delivery_failures(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    bot = mock_bot(monkeypatch)
    provider = MagicMock()
    provider.generate = AsyncMock()
    provider.__aenter__.return_value = provider
    factory = MagicMock(return_value=provider)
    monkeypatch.setattr(telegram_bot, "OpenAITextGenerator", factory)
    provider.generate.side_effect = [
        GenerationFailure.PROVIDER_ERROR,
        "",
        "undelivered",
        "rejected",
        "recovered",
    ]
    error_details = f"{FAKE_TOKEN} {TEST_API_KEY} {PRIVATE_BODY} {TEST_SYSTEM_PROMPT}"
    bot.send_message.side_effect = [
        None,
        None,
        TimedOut(error_details),
        BadRequest(error_details),
        None,
        None,
    ]
    inputs = tuple(
        update(i, text)
        for i, text in enumerate(
            (PRIVATE_BODY, "empty", "uncertain", "rejected", "next", "/start"), start=1
        )
    )
    bot.get_updates.side_effect = [
        inputs[:3],
        inputs[2:],
        Conflict(error_details),
    ]
    caplog.set_level(logging.INFO, logger=telegram_bot.LOG.name)
    settings = telegram_bot.BotSettings(
        FAKE_TOKEN,
        ACTOR,
        LLMSettings(True, TEST_API_KEY, "test-model", TEST_SYSTEM_PROMPT),
    )
    assert asyncio.run(telegram_bot.run(settings)) == 1
    assert [call.kwargs["text"] for call in bot.send_message.await_args_list] == [
        FALLBACK,
        FALLBACK,
        "undelivered",
        "rejected",
        "recovered",
        "eshopi-agent is ready.",
    ]
    assert [call.kwargs["offset"] for call in bot.get_updates.await_args_list] == [
        None,
        4,
        7,
    ]
    assert provider.generate.await_count == 5
    assert provider.generate.await_args.args[0].messages == (
        TextMessage("user", "next"),
    )
    provider.__aexit__.assert_awaited_once()
    factory.assert_called_once_with(TEST_API_KEY, "test-model")
    assert "update=1 actor=42 operation=generate result=provider_error" in caplog.text
    assert "update=2 actor=42 operation=generate result=unusable_output" in caplog.text
    assert "update=3 actor=42 operation=reply result=uncertain" in caplog.text
    assert all(sentinel not in caplog.text for sentinel in error_details.split())


def test_invalid_enabled_configuration_leaves_start_usable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bot = mock_bot(monkeypatch)
    factory = MagicMock()
    monkeypatch.setattr(telegram_bot, "OpenAITextGenerator", factory)
    bot.get_updates.side_effect = [
        (update(1, PRIVATE_BODY), update(2, "/start")),
        Conflict("stop"),
    ]
    settings = telegram_bot.BotSettings(
        FAKE_TOKEN, ACTOR, LLMSettings(enabled=True, api_key=TEST_API_KEY)
    )
    assert asyncio.run(telegram_bot.run(settings)) == 1
    factory.assert_not_called()
    assert [call.kwargs["text"] for call in bot.send_message.await_args_list] == [
        FALLBACK,
        "eshopi-agent is ready.",
    ]


def test_shutdown_during_generation_closes_both_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bot = mock_bot(monkeypatch)
    bot.get_updates.return_value = (update(1, PRIVATE_BODY),)
    generator = MagicMock()
    generator.__aenter__.return_value = generator
    monkeypatch.setattr(
        telegram_bot, "OpenAITextGenerator", MagicMock(return_value=generator)
    )

    async def exercise() -> None:
        started = asyncio.Event()

        async def generate(request: GenerationRequest) -> str:
            started.set()
            await asyncio.Future()
            return "unexpected"

        generator.generate = AsyncMock(side_effect=generate)
        settings = telegram_bot.BotSettings(
            FAKE_TOKEN, ACTOR, LLMSettings(True, TEST_API_KEY, "test-model")
        )
        task = asyncio.create_task(telegram_bot.run(settings))
        await asyncio.wait_for(started.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(exercise())
    bot.send_message.assert_not_awaited()
    bot.__aexit__.assert_awaited_once()
    generator.__aexit__.assert_awaited_once()


def test_llm_rechecks_same_chat_after_generation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bot = mock_bot(monkeypatch)
    provider, conversation = mock_conversation()
    monkeypatch.setattr(
        telegram_bot, "is_authorized", MagicMock(side_effect=[True, True, False])
    )
    asyncio.run(
        telegram_bot.handle_update(bot, update(1, PRIVATE_BODY), ACTOR, conversation)
    )
    provider.generate.assert_awaited_once()
    bot.send_message.assert_not_awaited()


def test_start_keeps_precedence_when_capability_reports_are_enabled() -> None:
    bot = MagicMock(spec=Bot)
    service = MagicMock(spec=TaskManagement)
    mode = telegram_bot.TaskMode(123, cast(TaskManagement, service))
    asyncio.run(
        telegram_bot.handle_update(bot, update(1, "/start"), ACTOR, task_mode=mode)
    )
    assert bot.send_message.call_args.kwargs["text"] == "eshopi-agent is ready."
    service.capability_report.assert_not_called()
    service.propose.assert_not_called()
    service.confirm.assert_not_called()
