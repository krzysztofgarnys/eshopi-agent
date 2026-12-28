import asyncio
from collections.abc import Mapping
from functools import partial
from typing import cast
from unittest.mock import AsyncMock

import pytest

from eshopi_agent.bot import conversation as conversation_module
from eshopi_agent.bot.conversation import FALLBACK, Conversation, LLMSettings
from eshopi_agent.shared.text_generation import (
    GenerationFailure,
    GenerationRequest,
    TextGenerator,
    TextMessage,
)

API_KEY = "test-api-key-sentinel"
TOKEN = "123:test-token-sentinel"
PROMPT = "test-instruction-sentinel"
ENV = {
    "ESHOPI_LLM_ENABLED": "true",
    "OPENAI_API_KEY": API_KEY,
    "OPENAI_MODEL": "test-model",
    "ESHOPI_SYSTEM_PROMPT": PROMPT,
}


def make_conversation(
    provider: AsyncMock, env: Mapping[str, str] = ENV
) -> Conversation:
    return Conversation(LLMSettings.from_env(env), TOKEN, cast(TextGenerator, provider))


def test_confirmed_pairs_used_in_order_and_prompt_is_separate() -> None:
    provider = AsyncMock(spec=TextGenerator)
    provider.generate.side_effect = ["first reply", "second reply"]

    async def run() -> None:
        conversation = make_conversation(provider)
        first = await conversation.prepare(42, "first question")
        assert first.text == "first reply"
        conversation.confirm(42, first)
        assert (await conversation.prepare(42, "follow-up")).text == "second reply"

    asyncio.run(run())
    first_request, second_request = [
        call.args[0] for call in provider.generate.await_args_list
    ]
    assert first_request.system_prompt == second_request.system_prompt == PROMPT
    assert first_request.messages == (TextMessage("user", "first question"),)
    assert second_request.messages == (
        TextMessage("user", "first question"),
        TextMessage("assistant", "first reply"),
        TextMessage("user", "follow-up"),
    )
    assert second_request.deadline_seconds == 10


def test_history_evicts_whole_pairs_and_resets_on_chat_change_and_restart() -> None:
    provider = AsyncMock(spec=TextGenerator)
    provider.generate.return_value = "answer"

    async def run() -> None:
        conversation = make_conversation(provider)
        for turn in range(7):
            reply = await conversation.prepare(42, str(turn))
            conversation.confirm(42, reply)
        await conversation.prepare(42, "follow-up")
        await conversation.prepare(99, "different")
        await conversation.prepare(42, "original")
        await make_conversation(provider).prepare(42, "after restart")

    asyncio.run(run())
    bounded, different, original, restarted = [
        call.args[0] for call in provider.generate.await_args_list[-4:]
    ]
    assert bounded.messages[:-1] == tuple(
        message
        for turn in range(1, 7)
        for message in (
            TextMessage("user", str(turn)),
            TextMessage("assistant", "answer"),
        )
    )
    assert different.messages == (TextMessage("user", "different"),)
    assert original.messages == (TextMessage("user", "original"),)
    assert restarted.messages == (TextMessage("user", "after restart"),)


def test_failed_and_unconfirmed_generation_are_excluded() -> None:
    provider = AsyncMock(spec=TextGenerator)
    provider.generate.side_effect = [
        GenerationFailure.PROVIDER_ERROR,
        "undelivered",
        "next",
    ]

    async def run() -> None:
        conversation = make_conversation(provider)
        failed = await conversation.prepare(42, "failed")
        assert failed.text == FALLBACK
        conversation.confirm(42, failed)
        await conversation.prepare(42, "unconfirmed")
        await conversation.prepare(42, "next")

    asyncio.run(run())
    assert provider.generate.await_args.args[0].messages == (
        TextMessage("user", "next"),
    )


def test_long_reply_retains_only_the_rendered_text() -> None:
    provider = AsyncMock(spec=TextGenerator)
    provider.generate.return_value = "a" * 2500

    async def run() -> str:
        conversation = make_conversation(provider)
        reply = await conversation.prepare(42, "question")
        conversation.confirm(42, reply)
        await conversation.prepare(42, "follow-up")
        return reply.text

    sent = asyncio.run(run())
    assert len(sent) == 2000
    assert sent.endswith("…")
    assert provider.generate.await_args.args[0].messages[1] == TextMessage(
        "assistant", sent
    )


@pytest.mark.parametrize(
    "env",
    [
        {**ENV, "OPENAI_API_KEY": ""},
        {**ENV, "OPENAI_MODEL": " "},
        {**ENV, "OPENAI_MODEL": API_KEY},
        {**ENV, "ESHOPI_SYSTEM_PROMPT": "x" * 2001},
        {**ENV, "ESHOPI_SYSTEM_PROMPT": API_KEY},
        {**ENV, "ESHOPI_SYSTEM_PROMPT": TOKEN},
    ],
)
def test_invalid_enabled_settings_make_no_generation_call(
    env: Mapping[str, str],
) -> None:
    provider = AsyncMock(spec=TextGenerator)
    reply = asyncio.run(make_conversation(provider, env).prepare(42, "safe"))
    assert reply.text == FALLBACK
    assert reply.outcome == "invalid_configuration"
    provider.generate.assert_not_awaited()


def test_whole_call_deadline_cancels_generation_and_recovers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = AsyncMock(spec=TextGenerator)
    monkeypatch.setattr(
        conversation_module,
        "GenerationRequest",
        partial(GenerationRequest, deadline_seconds=0.01),
    )

    async def hang(request: GenerationRequest) -> str:
        await asyncio.Future()
        return "unexpected"

    async def run() -> None:
        conversation = make_conversation(provider)
        provider.generate.side_effect = hang
        failed = await conversation.prepare(42, "slow")
        assert failed.text == FALLBACK
        assert failed.outcome == "timeout"
        conversation.confirm(42, failed)
        provider.generate.side_effect = None
        provider.generate.return_value = "recovered"
        assert (await conversation.prepare(42, "next")).text == "recovered"

    async def exercise() -> None:
        await asyncio.wait_for(run(), timeout=1)

    asyncio.run(exercise())
    assert provider.generate.await_count == 2
    assert provider.generate.await_args.args[0].messages == (
        TextMessage("user", "next"),
    )
