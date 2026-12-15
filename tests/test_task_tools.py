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
