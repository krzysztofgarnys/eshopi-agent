import asyncio
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import pytest
from openai import OpenAIError

from eshopi_agent import openai_llm
from eshopi_agent.llm import GenerationFailure, GenerationRequest, TextMessage

REQUEST = GenerationRequest(
    "test instruction",
    (
        TextMessage("user", "first"),
        TextMessage("assistant", "answer"),
        TextMessage("user", "follow-up"),
    ),
)


@pytest.fixture
def client_factory(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    client = MagicMock()
    client.responses.create = AsyncMock()
    client.close = AsyncMock()
    factory = MagicMock(return_value=client)
    monkeypatch.setattr(openai_llm, "AsyncOpenAI", factory)
    return factory


@pytest.fixture
def sdk(client_factory: MagicMock, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    monkeypatch.setattr(openai_llm, "DefaultAsyncHttpxClient", MagicMock())
    return cast(MagicMock, client_factory.return_value)


def test_requests_stateless_role_labelled_text_and_closes_client(
    sdk: MagicMock, client_factory: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport = MagicMock()
    monkeypatch.setattr(openai_llm, "DefaultAsyncHttpxClient", transport)
    sdk.responses.create.return_value = SimpleNamespace(
        status="completed", output_text="*plain*"
    )

    async def run() -> str | GenerationFailure:
        async with openai_llm.OpenAITextGenerator(
            "test-key", "chosen-model"
        ) as provider:
            return await provider.generate(REQUEST)

    assert asyncio.run(run()) == "*plain*"
    sdk.responses.create.assert_awaited_once_with(
        model="chosen-model",
        instructions="test instruction",
        input=[
            {"role": "user", "content": "first"},
            {"role": "assistant", "content": "answer"},
            {"role": "user", "content": "follow-up"},
        ],
        max_output_tokens=512,
        store=False,
        timeout=10,
    )
    sdk.close.assert_awaited_once()
    options = client_factory.call_args.kwargs
    assert options["base_url"] == "https://api.openai.com/v1"
    assert options["max_retries"] == 0
    assert transport.call_args.kwargs["follow_redirects"] is False
    assert transport.call_args.kwargs["trust_env"] is False


@pytest.mark.parametrize(
    ("status", "text"), [("completed", " "), ("incomplete", "partial")]
)
def test_unusable_output(sdk: MagicMock, status: str, text: str) -> None:
    sdk.responses.create.return_value = SimpleNamespace(status=status, output_text=text)
    assert asyncio.run(
        openai_llm.OpenAITextGenerator("fake", "test").generate(REQUEST)
    ) is (GenerationFailure.UNUSABLE_OUTPUT)


def test_sdk_error_is_sanitized(
    sdk: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    sdk.responses.create.side_effect = OpenAIError("raw-secret-error")
    assert asyncio.run(
        openai_llm.OpenAITextGenerator("test-key", "test").generate(REQUEST)
    ) is (GenerationFailure.PROVIDER_ERROR)
    sdk.responses.create.assert_awaited_once()
    assert "raw-secret-error" not in caplog.text
