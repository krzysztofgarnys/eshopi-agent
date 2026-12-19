import pytest

from eshopi_agent.bot.conversational_email_replies import (
    interpret,
    revision_instruction,
)
from eshopi_agent.bot.email_reply_repository import shorten_draft
from eshopi_agent.worker.openai_email_reply import ReplyChoice, render_draft


@pytest.mark.parametrize(
    ("text", "action", "locale", "ordinal"),
    [
        ("Show me recent email in shop", "discover", "en", None),
        ("Pokaż ostatnie e-maile z konta shop", "discover", "pl", None),
        ("Reply to the first email.", "draft", "en", 1),
        ("Odpisz na pierwszy e-mail", "draft", "pl", 1),
        ("Skróć tę odpowiedź", "shorten", "pl", None),
        ("Regenerate this reply in Polish", "regenerate", "en", None),
    ],
)
def test_bilingual_interpretation(
    text: str, action: str, locale: str, ordinal: int | None
) -> None:
    intent = interpret(text)
    assert intent is not None
    assert (intent.action, intent.locale, intent.ordinal) == (action, locale, ordinal)


def test_negated_or_quoted_commands_do_not_execute() -> None:
    assert interpret("Do not send this reply") is None
    assert interpret('"Send this reply"') is None


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("Po polsku, proszę.", "pl"),
        ("Please write a Polish response.", "pl"),
        ("Napisz angielską odpowiedź.", "en"),
        ("Please switch the reply to English.", "en"),
        ("Przetłumacz odpowiedź na angielski.", "en"),
        ("Make it more polite.", None),
        ("Please write it in English, not in Polish.", "en"),
    ],
)
def test_revision_language_is_an_explicit_override(
    text: str, language: str | None
) -> None:
    intent = revision_instruction(text)
    assert (intent.action, intent.language) == ("regenerate", language)
    assert intent.data == text


def test_conflicting_explicit_languages_require_clarification() -> None:
    assert (
        revision_instruction("Reply in English and in Polish.").action
        == "ambiguous_language"
    )


def test_shortening_retains_substance_and_literal_facts() -> None:
    choice = ReplyChoice(language="en", phrases=["thanks", "order_number", "closing"])
    fact = "Thank you for your message."
    result = render_draft(choice, (fact,), "en")
    assert result is not None
    assert shorten_draft(result.body, list(result.courtesy_spans)) == (
        "Could you please share your order number?\n\n" + fact
    )
    assert shorten_draft(result.body, None) is None
