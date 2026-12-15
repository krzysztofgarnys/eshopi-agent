from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from eshopi_agent.bot.task_tools import CreateArgs
from eshopi_agent.shared.tasks import Frequency

FIELDS: dict[str, object] = {
    "name": "Stock check",
    "reminder_text": "Count shelves",
    "frequency": "interval",
    "interval_value": 5,
    "interval_unit": "minutes",
    "weekday": None,
    "local_time": None,
    "time_zone": None,
}


def test_interval_and_calendar_schedule_normalization() -> None:
    assert CreateArgs.model_validate(FIELDS).normalized().interval_minutes == 5
    hourly = CreateArgs.model_validate(
        FIELDS | {"interval_value": 2, "interval_unit": "hours"}
    )
    assert hourly.normalized().interval_minutes == 120
    daily = FIELDS | {
        "frequency": "daily",
        "interval_value": None,
        "interval_unit": None,
        "local_time": "09:05",
        "time_zone": "Europe/Warsaw",
    }
    schedule = CreateArgs.model_validate(daily).normalized().definition().schedule
    assert schedule.frequency == Frequency.DAILY
    assert schedule.time_zone == ZoneInfo("Europe/Warsaw").key
    weekly = CreateArgs.model_validate(daily | {"frequency": "weekly", "weekday": 1})
    assert weekly.normalized().weekday == 1


@pytest.mark.parametrize(
    ("unit", "minutes"), [("minute", 2), ("minutes", 2), ("hour", 120), ("hours", 120)]
)
def test_singular_and_plural_units_normalize(unit: str, minutes: int) -> None:
    args = CreateArgs.model_validate(
        FIELDS | {"interval_value": 2, "interval_unit": unit}
    )
    assert args.normalized().interval_minutes == minutes


@pytest.mark.parametrize(
    ("source", "minutes"),
    [
        ("Monitor shop every minute", 1),
        ("Please monitor shop every hour.", 60),
        ('Create a reminder with text "Check every minute" every 2 hours', 120),
        ("Add a reminder every 15 minutes", 15),
    ],
)
def test_explicit_interval_supplies_only_written_fields(
    source: str, minutes: int
) -> None:
    args = CreateArgs.model_validate(
        FIELDS | {"frequency": None, "interval_value": None, "interval_unit": None}
    )
    assert args.normalized(source).interval_minutes == minutes


@pytest.mark.parametrize(
    ("source", "change"),
    [
        ("Monitor shop every minutes", {}),
        ("Monitor shop every 2", {}),
        ("Monitor shop every 2", {"interval_value": 2, "interval_unit": "minutes"}),
        ("Monitor shop regularly", {}),
        ("Monitor shop every minute or every hour", {}),
        ("Monitor shop every minute?", {}),
        ("Don't monitor shop every minute", {}),
        ('Create a reminder with text "Check every minute"', {}),
        ("Monitor shop every 0 minutes", {}),
        ("Monitor shop every 40000000 hours", {}),
        ("Monitor shop every 1.5 hours", {}),
        (
            "Monitor shop every 1.5 hours",
            {"interval_value": 1, "interval_unit": "hour"},
        ),
        ("Monitor shop every minute", {"interval_value": 5}),
        ("Monitor shop every minute", {"interval_unit": "hour"}),
        (
            "Monitor shop every minute",
            {"frequency": "daily", "local_time": "09:00", "time_zone": "UTC"},
        ),
        ("Monitor shop every minute", {"weekday": 1}),
    ],
)
def test_incomplete_ambiguous_or_conflicting_intervals_are_rejected(
    source: str, change: dict[str, object]
) -> None:
    args = CreateArgs.model_validate(
        FIELDS | {"interval_value": None, "interval_unit": None} | change
    )
    with pytest.raises(ValueError):
        args.normalized(source)


def test_missing_structured_field_is_not_treated_as_explicit_null() -> None:
    incomplete = {
        key: value for key, value in FIELDS.items() if key != "interval_value"
    }
    with pytest.raises(ValidationError):
        CreateArgs.model_validate(incomplete)


@pytest.mark.parametrize(
    "change",
    [
        {"interval_value": 0},
        {"interval_value": True},
        {"interval_unit": "weeks"},
        {"interval_value": 40000000, "interval_unit": "hours"},
        {"weekday": 1},
        {"interval_value": None},
        {"name": "\u202e"},
        {
            "frequency": "daily",
            "interval_value": None,
            "interval_unit": None,
            "local_time": "24:00",
            "time_zone": "UTC",
        },
        {
            "frequency": "daily",
            "interval_value": None,
            "interval_unit": None,
            "local_time": "09:00",
            "time_zone": "+01:00",
        },
        {
            "frequency": "weekly",
            "interval_value": None,
            "interval_unit": None,
            "local_time": "09:00",
            "time_zone": "UTC",
        },
    ],
)
def test_invalid_schedule_never_normalizes(change: dict[str, object]) -> None:
    with pytest.raises((ValidationError, ValueError)):
        CreateArgs.model_validate(FIELDS | change).normalized()
