"""Recognize literal parcel facts supplied by the operator during a revision."""

import re

TRACKING_REFERENCE = re.compile(
    r"(?P<label>\b(?:tracking number(?: is)?|numer (?:śledzenia|przesyłki)(?: to)?)[: ]+)"
    r"[0-9]{7,30}(?=$|\s|[.!?,;](?:\s|$))",
    re.IGNORECASE,
)
_PARCEL_LOCATION = re.compile(
    r"(?:(?:the )?(?:parcel|package|shipment) is (?:currently )?in |"
    r"(?:paczka|przesyłka) (?:jest|znajduje się) w |"
    r"(?:parcel location|package location|shipment location|lokalizacja (?:paczki|przesyłki)):\s*)"
    r"[^\W\d_]+(?:[ -][^\W\d_]+){0,4}",
    re.IGNORECASE,
)
_FACT_LEAD_IN = re.compile(
    r"^(?:please )?(?:(?:add|say|mention|tell (?:them|the customer|the buyer)) that|"
    r"(?:dodaj|napisz|wspomnij|poinformuj klienta),? że) ",
    re.IGNORECASE,
)
_FACT_SEPARATOR = re.compile(
    r"\r?\n|[.!?;](?:\s+|$)|,?\s+(?:and|oraz|i|a)\s+", re.IGNORECASE
)


def parcel_facts(instructions: str) -> tuple[str, ...]:
    facts: list[str] = []
    for clause in _FACT_SEPARATOR.split(instructions):
        text = " ".join(clause.split())
        fact = _FACT_LEAD_IN.sub("", text.removeprefix("- ").removeprefix("• "))
        tracking = re.sub(r"^(?:its |the |jej )", "", fact, flags=re.IGNORECASE)
        if 1 <= len(fact) <= 160 and (
            _PARCEL_LOCATION.fullmatch(fact) or TRACKING_REFERENCE.fullmatch(tracking)
        ):
            if fact not in facts:
                facts.append(fact)
    return tuple(facts[:5])
