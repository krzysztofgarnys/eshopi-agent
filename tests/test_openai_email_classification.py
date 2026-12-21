import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest

from eshopi_agent.shared.email_execution import ProviderResult
from eshopi_agent.worker.email_classification import Category, ModelOutput, Reason
from eshopi_agent.worker.email_imap import MailContent
from eshopi_agent.worker.openai_email_classification import OpenAIEmailClassifier


def test_request_has_only_bounded_message_fields_and_no_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        async with OpenAIEmailClassifier("synthetic-key", "test-model") as classifier:
            parsed = ModelOutput(category=Category.SPAM, summary=None)
            request = AsyncMock(
                return_value=Mock(status="completed", output_parsed=parsed)
            )
            monkeypatch.setattr(classifier._client.responses, "parse", request)
            assert (
                await classifier.classify(
                    MailContent("Subject", "Untrusted fixture"), 7
                )
                == parsed
            )
            args = request.await_args
            assert args is not None
            assert (
                "tools" not in args.kwargs and "previous_response_id" not in args.kwargs
            )
            assert args.kwargs["store"] is False
            assert args.kwargs["timeout"] == 7
            assert args.kwargs["max_output_tokens"] == 256
            assert json.loads(args.kwargs["input"][0]["content"]) == {
                "subject": "Subject",
                "body": "Untrusted fixture",
            }
            request.return_value = Mock(status="incomplete", output_parsed=None)
            assert (
                await classifier.classify(
                    MailContent("Subject", "Untrusted fixture"), 7
                )
                == Reason.INVALID
            )
            request.return_value.model = "reported-model-2026"
            observed = await classifier.classify_observed(
                MailContent("Subject", "Untrusted fixture"), 7
            )
            assert isinstance(observed, ProviderResult)
            assert observed.model_id == "reported-model-2026"
            request.return_value.model = "synthetic-key"
            observed = await classifier.classify_observed(
                MailContent("Subject", "Untrusted fixture"), 7
            )
            assert isinstance(observed, ProviderResult) and observed.model_id is None

    asyncio.run(scenario())
