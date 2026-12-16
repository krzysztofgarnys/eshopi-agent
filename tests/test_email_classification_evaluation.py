import pytest

from eshopi_agent.worker.email_classification import (
    Category,
    ModelOutput,
    Reason,
    minimize,
    validate,
)
from eshopi_agent.worker.email_imap import MailContent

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
