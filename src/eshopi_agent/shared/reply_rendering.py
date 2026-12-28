"""Render the approved reply phrases and operator facts locally."""

import re
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, ConfigDict

type Language = Literal["en", "pl"]
type Phrase = Literal["thanks", "order_number", "details", "closing"]

PHRASES: dict[Language, dict[Phrase, str]] = {
    "en": {
        "thanks": "Thank you for your message.",
        "order_number": "Could you please share your order number?",
        "details": "Could you please provide a little more detail about your request?",
        "closing": "Kind regards",
    },
    "pl": {
        "thanks": "Dziękuję za wiadomość.",
        "order_number": "Proszę o podanie numeru zamówienia.",
        "details": "Proszę o podanie dodatkowych szczegółów dotyczących sprawy.",
        "closing": "Z poważaniem",
    },
}

NO_QUESTIONS = re.compile(
    r"\b(?:(?:do not|don['’]t|never) (?:ask|request)|"
    r"(?:without|avoid) asking|"
    r"no (?:more |additional |follow[- ]up )?questions|"
    r"nie (?:pytaj|dopytuj|proś|zadawaj pytań|zadawaj (?:dodatkowych|kolejnych) pytań)|"
    r"bez (?:dodatkowych |kolejnych )?pytań)\b",
    re.IGNORECASE,
)
QUESTION_PHRASES: frozenset[Phrase] = frozenset({"order_number", "details"})


class ReplyChoice(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    language: Language | None
    phrases: list[Phrase]


@dataclass(frozen=True)
class RenderedReply:
    body: str = field(repr=False)
    courtesy_spans: tuple[int, ...] = ()


def render_draft(
    choice: ReplyChoice,
    facts: tuple[str, ...],
    language: Language | None,
    *,
    allow_questions: bool = True,
) -> RenderedReply | None:
    if (
        choice.language is None
        or (language is not None and language != choice.language)
        or len(choice.phrases) > len(PHRASES[choice.language])
        or len(set(choice.phrases)) != len(choice.phrases)
    ):
        return None
    phrases = PHRASES[choice.language]
    paragraphs = [
        (phrases[phrase], phrase == "thanks")
        for phrase in choice.phrases
        if phrase != "closing" and (allow_questions or phrase not in QUESTION_PHRASES)
    ]
    paragraphs.extend((fact, False) for fact in facts)
    if not paragraphs:
        return None
    if "closing" in choice.phrases:
        paragraphs.append((phrases["closing"], True))
    body = "\n\n".join(text for text, _ in paragraphs)
    spans: list[int] = []
    offset = 0
    if any(not optional for _, optional in paragraphs):
        for index, (text, optional) in enumerate(paragraphs):
            end = offset + len(text)
            if optional:
                spans.extend(
                    (offset, end + 2)
                    if index + 1 < len(paragraphs)
                    else (offset - 2, end)
                )
            offset = end + 2
    return RenderedReply(body, tuple(spans))


def render_reply(
    choice: ReplyChoice, facts: tuple[str, ...], language: Language | None
) -> str | None:
    result = render_draft(choice, facts, language)
    return result.body if result else None


def shorten_draft(body: str, spans: list[int] | None) -> str | None:
    if spans is None or len(spans) not in {2, 4}:
        return None
    parts: list[str] = []
    offset = 0
    for start, end in zip(spans[::2], spans[1::2], strict=True):
        if not offset <= start < end <= len(body):
            return None
        parts.append(body[offset:start])
        offset = end
    parts.append(body[offset:])
    shortened = "".join(parts).strip("\n")
    return shortened if shortened.strip() and len(shortened) < len(body) else None
