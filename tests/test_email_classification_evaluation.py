import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import httpx2 as httpx
import pytest
from openai import APIStatusError, APITimeoutError, RateLimitError

from eshopi_agent.integrations.openai_classification import (
    OpenAIEmailClassifier,
    retry_minimum,
)
from eshopi_agent.shared.classification import Category, ModelOutput, Reason, Result
from eshopi_agent.shared.email_message import MailContent
from eshopi_agent.worker.email_classification import minimize, validate

PILOT = {
    Category.IMPORTANT: (
        "The site will close tomorrow because of a water leak.",
        "Delivery has moved from today to next Monday.",
        "The payment deadline is today at noon.",
        "Our warehouse lost power and shipping is paused.",
    ),
    Category.RESPONSE: (
        "Please confirm whether you can meet on Friday.",
        "Could you send your preferred appointment time?",
        "Which of the two delivery dates should we reserve?",
        "Can you confirm the quantity on your order?",
    ),
    Category.INFORMATIONAL: (
        "This week's newsletter has been published.",
        "Here is your monthly usage report for your files.",
        "The summary of yesterday's meeting is available.",
        "The team directory was refreshed this month.",
    ),
    Category.SPAM: (
        "You won a prize in a competition you never entered.",
        "Buy followers with this once-in-a-lifetime offer.",
        "Your bank supposedly needs gift cards to unlock your account.",
        "An unknown sender promises a guaranteed fortune for an up-front fee.",
    ),
}


@pytest.mark.parametrize("category", tuple(PILOT))
def test_pilot_shape_and_category_contract(category: Category) -> None:
    assert len(PILOT[category]) == 4
    result = validate(
        ModelOutput(category=category, summary="A sender reports a scheduling matter."),
        MailContent("Fixture", PILOT[category][0]),
        (),
    )
    assert result.category == category
    assert (result.summary is not None) == category.eligible


def test_unsafe_input_abstains_and_generated_instructions_are_withheld() -> None:
    assert minimize(MailContent("Subject", "Password: sentinel"), ()) is None
    content = minimize(
        MailContent("Notice", "A test body\n> quoted history\n--\nsignature"), ()
    )
    assert content == MailContent("Notice", "A test body")
    assert content is not None
    for summary in (
        "Click https://example.test.",
        "Reply immediately.",
        "A test body",
        "A hidden token fixture-token is present.",
        "A name\ncan be sent.",
    ):
        result = validate(
            ModelOutput(category=Category.IMPORTANT, summary=summary),
            content,
            ("fixture-token",),
        )
        assert result.category == Category.IMPORTANT
        assert result.summary is None and result.reason == Reason.WITHHELD


def test_classifier_differentiates_permanent_rejection_from_uncertainty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        request = httpx.Request("POST", "https://example.test")
        limit = httpx.Response(429, request=request, headers={"Retry-After": "1100"})
        denied = httpx.Response(401, request=request)
        invalid = httpx.Response(422, request=request)
        server = httpx.Response(503, request=request)
        mock = AsyncMock(
            side_effect=[
                RateLimitError("fixture", response=limit, body={}),
                RateLimitError(
                    "fixture", response=limit, body={"code": "insufficient_quota"}
                ),
                APIStatusError("fixture", response=denied, body={}),
                APIStatusError("fixture", response=invalid, body={}),
                APIStatusError("fixture", response=server, body={}),
                APITimeoutError(request),
            ]
        )
        async with OpenAIEmailClassifier("fixture-key", "fixture-model") as classifier:
            monkeypatch.setattr(classifier._client.responses, "parse", mock)
            content = MailContent("Fixture", "Fixture body")
            assert await classifier.classify(content, 1) == Result(
                reason=Reason.TEMPORARY, retry_after=timedelta(seconds=1100)
            )
            for expected in (
                Reason.CONFIGURATION,
                Reason.CONFIGURATION,
                Reason.INVALID,
                Reason.UNCERTAIN,
                Reason.UNCERTAIN,
            ):
                assert await classifier.classify(content, 1) == expected

    asyncio.run(scenario())
    now = datetime(2026, 12, 19, 12, tzinfo=UTC)
    assert retry_minimum("Sat, 19 Dec 2026 12:20:00 GMT", now) == timedelta(minutes=20)
    assert retry_minimum("invalid", now) == timedelta()
