import asyncio
import json
from datetime import UTC, datetime
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from telegram import Bot, Chat, Message, MessageOriginHiddenUser, Update, User

from eshopi_agent.bot.capabilities import INTERPRET
from eshopi_agent.bot.runtime import TaskMode, handle_update
from eshopi_agent.bot.task_confirmation import TTL_SECONDS, Origin, PreviewReply
from eshopi_agent.bot.task_management import (
    BAD_CONFIRMATION,
    GUIDANCE,
    UNAVAILABLE,
    TaskManagement,
)
from eshopi_agent.persistence.conversation.capability_gaps import PostgresCapabilityGaps
from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.shared.tasks import TaskStore
from eshopi_agent.shared.text_generation import (
    FunctionProposal,
    FunctionProposer,
    GenerationFailure,
)

PHRASE = "Enable automatic replies to incoming email"
SCOPE = Scope(42, 43, 123)
KEY = "telegram:123:43:90"
NOW = 10_000


def gap_proposal(capability_id: str, locale: str = "en") -> FunctionProposal:
    return FunctionProposal(
        INTERPRET,
        json.dumps(
            {
                "disposition": "missing",
                "capability_id": capability_id,
                "request_kind": "direct_affirmative",
                "locale": locale,
            }
        ),
    )


def service_with_mocks() -> tuple[TaskManagement, AsyncMock, AsyncMock]:
    provider = AsyncMock(spec=FunctionProposer)
    store = cast(TaskStore, AsyncMock(spec=PostgresTaskStore))
    provider.propose.return_value = gap_proposal("email.auto_reply")
    gaps = AsyncMock(spec=PostgresCapabilityGaps)
    service = TaskManagement(
        SCOPE.actor,
        SCOPE.bot,
        cast(FunctionProposer, provider),
        store,
        (),
        clock=lambda: NOW,
        gaps=cast(PostgresCapabilityGaps, gaps),
    )
    return service, provider, gaps


@pytest.mark.parametrize(
    ("outcome", "notice"),
    [
        ("saved", "Recorded this capability gap."),
        ("duplicate", "already recorded for this request"),
        ("unverified", "Could not verify recording"),
    ],
)
def test_named_gap_uses_original_origin_and_only_acknowledges_verified_save(
    outcome: str, notice: str
) -> None:
    service, provider, gaps = service_with_mocks()
    gaps.record.return_value = outcome

    async def verify() -> None:
        preview = await service.propose(Origin(SCOPE, KEY, NOW), PHRASE, 777)
        gaps.record.assert_not_awaited()
        reply = await service.confirm(
            SCOPE, PreviewReply(preview.text, SCOPE.bot, SCOPE.chat), 778
        )
        assert notice in reply.text
        assert PHRASE not in preview.text

    asyncio.run(verify())
    gaps.record.assert_awaited_once_with(
        SCOPE, KEY, "email.auto_reply", "Automatic email replies"
    )
    provider.propose.assert_awaited_once()
    request, definitions = provider.propose.await_args.args
    assert all(
        item.identifier in request.system_prompt for item in service.capabilities
    )
    assert INTERPRET in {definition.name for definition in definitions}


@pytest.mark.parametrize(
    ("scope", "key", "received_at"),
    [
        (Scope(99, 43, 123), KEY, NOW),
        (Scope(42, 43, 99), KEY, NOW),
        (SCOPE, "telegram:123:44:90", NOW),
        (SCOPE, KEY, NOW - TTL_SECONDS),
        (SCOPE, KEY, NOW + 2),
    ],
)
def test_invalid_or_stale_origin_cannot_record(
    scope: Scope, key: str, received_at: int
) -> None:
    service, provider, gaps = service_with_mocks()
    asyncio.run(service.propose(Origin(scope, key, received_at), PHRASE, 777))
    gaps.record.assert_not_called()
    assert provider.propose.await_count <= 1


def test_expiry_during_semantic_inference_prevents_capture() -> None:
    service, provider, gaps = service_with_mocks()
    response = provider.propose.return_value

    async def delayed_proposal(*args: object) -> FunctionProposal:
        service._clock = lambda: NOW + TTL_SECONDS
        return cast(FunctionProposal, response)

    provider.propose.side_effect = delayed_proposal
    reply = asyncio.run(service.propose(Origin(SCOPE, KEY, NOW), PHRASE, 777))
    assert "fresh request" in reply.text
    provider.propose.assert_awaited_once()
    gaps.record.assert_not_awaited()


@pytest.mark.parametrize(
    ("text", "locale", "capability_id", "label"),
    [
        (
            "Download my Allegro orders",
            "en",
            "orders.import.allegro",
            "Import orders (ALLEGRO)",
        ),
        (
            "I'd like you to download my Allegro orders.",
            "en",
            "orders.import.allegro",
            "Import orders (ALLEGRO)",
        ),
        (
            "Pobierz moje zamówienia z Allegro",
            "pl",
            "orders.import.allegro",
            "Import orders (ALLEGRO)",
        ),
        (
            "Proszę pobrać moje zamówienia z Allegro.",
            "pl",
            "orders.import.allegro",
            "Import orders (ALLEGRO)",
        ),
        (
            "Export my orders to Allegro.",
            "en",
            "orders.export.allegro",
            "Export orders (ALLEGRO)",
        ),
        (
            "Zsynchronizuj moje stany magazynowe z Allegro.",
            "pl",
            "allegro.stock_sync",
            "Allegro inventory synchronization",
        ),
        (
            "Write my receipts out as CSV",
            "en",
            "receipts.export.csv",
            "Export receipts (CSV)",
        ),
        (
            "Zapisz moje paragony w pliku CSV",
            "pl",
            "receipts.export.csv",
            "Export receipts (CSV)",
        ),
    ],
)
def test_bilingual_discovery_uses_one_proposal_and_only_safe_metadata(
    text: str, locale: str, capability_id: str, label: str
) -> None:
    service, provider, gaps = service_with_mocks()
    provider.propose.return_value = gap_proposal(capability_id, locale)
    gaps.record.return_value = "pending"

    async def verify() -> None:
        preview = await service.propose(Origin(SCOPE, KEY, NOW), text, 777)
        assert label in preview.text
        assert text not in preview.text
        assert "/confirm" in preview.text
        gaps.record.assert_not_awaited()
        reply = await service.confirm(
            SCOPE, PreviewReply(preview.text, SCOPE.bot, SCOPE.chat), 778
        )
        assert "human review" in reply.text

    asyncio.run(verify())
    gaps.record.assert_awaited_once_with(SCOPE, KEY, capability_id, label)
    provider.propose.assert_awaited_once()


@pytest.mark.parametrize(
    "arguments",
    [
        "{}",
        '{"disposition":"missing","disposition":"implemented"}',
        '{"disposition":"unsupported"}',
        '{"disposition":"missing","capability_id":"orders.import.allegro","request_kind":null,"locale":"en"}',
        '{"disposition":"ambiguous","capability_id":"orders.import.allegro","request_kind":null,"locale":"en"}',
        '{"disposition":"missing","capability_id":"orders.import.allegro","request_kind":"direct_affirmative","locale":"en","description":"untrusted"}',
    ],
)
def test_invalid_semantic_function_never_falls_through_to_execution(
    arguments: str,
) -> None:
    service, provider, gaps = service_with_mocks()
    provider.propose.return_value = FunctionProposal(INTERPRET, arguments)
    assert (
        asyncio.run(service.propose(Origin(SCOPE, KEY, NOW), PHRASE, 777)).text
        == GUIDANCE
    )
    provider.propose.assert_awaited_once()
    gaps.record.assert_not_awaited()


def test_forwarded_gap_never_reaches_recognizer() -> None:
    service, provider, gaps = service_with_mocks()
    bot = MagicMock(spec=Bot)
    now = datetime.now(UTC)
    message = Message(
        90,
        now,
        Chat(SCOPE.chat, "private"),
        from_user=User(SCOPE.actor, "Operator", False),
        text=PHRASE,
        forward_origin=MessageOriginHiddenUser(now, "Synthetic Sender"),
    )
    asyncio.run(
        handle_update(
            bot,
            Update(777, message=message),
            SCOPE.actor,
            task_mode=TaskMode(SCOPE.bot, service),
        )
    )
    gaps.record.assert_not_called()
    provider.propose.assert_not_called()


def test_configuration_clarification_and_provider_failure_never_record_gaps() -> None:
    async def verify() -> None:
        service, provider, gaps = service_with_mocks()
        origin = Origin(SCOPE, KEY, NOW)
        provider.propose.return_value = FunctionProposal(
            INTERPRET,
            json.dumps(
                {
                    "disposition": "implemented",
                    "capability_id": "enable_email_classification",
                    "request_kind": None,
                    "locale": "pl",
                }
            ),
        )
        blocked = await service.propose(
            origin, "Włącz klasyfikację AI dla konta shop", 777
        )
        assert "configuration" in blocked.text
        provider.propose.assert_awaited_once()
        provider.propose.return_value = None
        assert (await service.propose(origin, "Enable Bluetooth", 778)).text == GUIDANCE
        provider.propose.return_value = GenerationFailure.TIMEOUT
        assert (await service.propose(origin, "List tasks", 779)).text == UNAVAILABLE
        gaps.record.assert_not_called()

    asyncio.run(verify())


@pytest.mark.parametrize(
    ("proposal", "expected", "code"),
    [
        (None, GUIDANCE, "clarification_needed"),
        (
            FunctionProposal(
                INTERPRET,
                '{"disposition":"ambiguous","capability_id":null,"request_kind":null,"locale":"pl"}',
            ),
            GUIDANCE,
            "ambiguous",
        ),
        (
            FunctionProposal(
                INTERPRET,
                '{"disposition":"missing","capability_id":"orders.import.allegro","request_kind":null,"locale":"pl"}',
            ),
            GUIDANCE,
            "invalid_arguments",
        ),
        (
            FunctionProposal(
                INTERPRET, '{"action_evidence":"synthetic-private-marker"}'
            ),
            GUIDANCE,
            "invalid_arguments",
        ),
        (GenerationFailure.TIMEOUT, UNAVAILABLE, "timeout"),
        (GenerationFailure.PROVIDER_ERROR, UNAVAILABLE, "provider_error"),
        (GenerationFailure.UNUSABLE_OUTPUT, UNAVAILABLE, "unusable_output"),
    ],
)
def test_hypothetical_distinguishes_clarification_from_provider_failure(
    proposal: FunctionProposal | GenerationFailure | None,
    expected: str,
    code: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service, provider, gaps = service_with_mocks()
    text = "Czy w przyszłości będziesz potrafił pobierać zamówienia z Allegro?"
    provider.propose.return_value = proposal
    with caplog.at_level("INFO", logger="eshopi_agent.task_management"):
        assert (
            asyncio.run(service.propose(Origin(SCOPE, KEY, NOW), text, 777)).text
            == expected
        )
    assert f"result={code} " in caplog.text
    assert text not in caplog.text
    assert "synthetic-private-marker" not in caplog.text
    gaps.record.assert_not_awaited()
    provider.propose.assert_awaited_once()


@pytest.mark.parametrize(
    ("text", "capability_id"),
    [
        (
            "My system automatically replied to all incoming emails yesterday.",
            "email.auto_reply",
        ),
        ("Automatic replies to incoming email are useful.", "email.auto_reply"),
        ("Import my orders from Allegro used to work.", "orders.import.allegro"),
        (
            "Pobierz moje zamówienia z Allegro to etykieta przycisku.",
            "orders.import.allegro",
        ),
        ("Export my Allegro orders.", "orders.import.allegro"),
        (
            "Import my Allegro orders, exporting them to my storefront.",
            "orders.import.allegro",
        ),
        ("Przestań importować moje zamówienia z Allegro.", "orders.import.allegro"),
        ("Może zaimportuj moje zamówienia z Allegro.", "orders.import.allegro"),
        (
            "Czy w przyszłości będziesz potrafił pobierać zamówienia z Allegro?",
            "orders.import.allegro",
        ),
    ],
)
def test_misleading_valid_proposal_cannot_write_without_confirmation(
    text: str, capability_id: str
) -> None:
    service, provider, gaps = service_with_mocks()
    provider.propose.return_value = gap_proposal(capability_id)
    preview = asyncio.run(service.propose(Origin(SCOPE, KEY, NOW), text, 777))
    assert "records demand only" in preview.text
    assert text not in preview.text
    assert not gaps.mock_calls
    provider.propose.assert_awaited_once()


def test_existing_task_list_has_no_gap_store_dependency() -> None:
    service, provider, gaps = service_with_mocks()
    store = cast(AsyncMock, service._store)
    store.list.return_value = ()
    provider.propose.return_value = FunctionProposal("list_tasks", "{}")
    reply = asyncio.run(service.propose(Origin(SCOPE, KEY, NOW), "List tasks", 777))
    assert "No reminders or email monitors" in reply.text
    assert not gaps.mock_calls
    provider.propose.assert_awaited_once()
    store.list.assert_awaited_once_with(SCOPE.actor)


def test_gap_preview_requires_trusted_confirmation_and_reuses_original_delivery() -> (
    None
):
    async def verify() -> None:
        service, provider, gaps = service_with_mocks()
        provider.propose.return_value = gap_proposal("orders.import.allegro", "pl")
        gaps.record.return_value = "pending"
        preview = await service.propose(
            Origin(SCOPE, KEY, NOW), "Proszę pobrać moje zamówienia z Allegro.", 777
        )
        assert not gaps.mock_calls
        assert "Import orders (ALLEGRO)" in preview.text
        assert "/confirm" in preview.text
        assert "moje zamówienia" not in preview.text
        forged = PreviewReply(
            preview.text.replace("ALLEGRO", "OTHER"), SCOPE.bot, SCOPE.chat
        )
        trusted = PreviewReply(preview.text, SCOPE.bot, SCOPE.chat)
        assert (await service.confirm(SCOPE, forged, 778)).text == BAD_CONFIRMATION
        assert (
            await service.confirm(Scope(SCOPE.actor, 44, SCOPE.bot), trusted, 778)
        ).text == BAD_CONFIRMATION
        restarted, restarted_provider, restarted_gaps = service_with_mocks()
        assert (await restarted.confirm(SCOPE, trusted, 778)).text == BAD_CONFIRMATION
        assert not restarted_gaps.mock_calls
        restarted_provider.propose.assert_not_awaited()
        service._clock = lambda: NOW + TTL_SECONDS
        service.confirmation._clock = service._clock
        assert (await service.confirm(SCOPE, trusted, 778)).text == BAD_CONFIRMATION
        service._clock = lambda: NOW
        service.confirmation._clock = service._clock
        gaps.record.assert_not_awaited()
        await service.confirm(SCOPE, trusted, 779)
        assert (await service.confirm(SCOPE, trusted, 780)).text == BAD_CONFIRMATION
        gaps.record.assert_awaited_once_with(
            SCOPE, KEY, "orders.import.allegro", "Import orders (ALLEGRO)"
        )
        provider.propose.assert_awaited_once()

    asyncio.run(verify())


def test_only_direct_telegram_confirmation_of_bot_preview_captures_gap() -> None:
    async def verify() -> None:
        service, provider, gaps = service_with_mocks()
        gaps.record.return_value = "saved"
        bot = MagicMock(spec=Bot)
        mode = TaskMode(SCOPE.bot, service)
        date = datetime.fromtimestamp(NOW, UTC)
        chat = Chat(SCOPE.chat, "private")
        actor = User(SCOPE.actor, "Operator", False)
        sender_bot = User(SCOPE.bot, "Bot", True)
        await handle_update(
            bot,
            Update(777, message=Message(90, date, chat, from_user=actor, text=PHRASE)),
            SCOPE.actor,
            task_mode=mode,
        )
        preview_text = bot.send_message.call_args.kwargs["text"]
        gaps.record.assert_not_awaited()
        signed = Message(91, date, chat, from_user=sender_bot, text=preview_text)
        unsigned_sender = Message(91, date, chat, from_user=actor, text=preview_text)
        for number, reply_to, forward_origin in (
            (92, None, None),
            (93, unsigned_sender, None),
            (94, signed, MessageOriginHiddenUser(date, "Forwarded sender")),
            (95, signed, None),
            (96, signed, None),
        ):
            await handle_update(
                bot,
                Update(
                    number,
                    message=Message(
                        number,
                        date,
                        chat,
                        from_user=actor,
                        text="/confirm",
                        reply_to_message=reply_to,
                        forward_origin=forward_origin,
                    ),
                ),
                SCOPE.actor,
                task_mode=mode,
            )
            if number < 95:
                gaps.record.assert_not_awaited()
        gaps.record.assert_awaited_once_with(
            SCOPE, KEY, "email.auto_reply", "Automatic email replies"
        )
        provider.propose.assert_awaited_once()
        assert "record_capability_gap" not in {
            definition.name for definition in provider.propose.await_args.args[1]
        }

    asyncio.run(verify())
