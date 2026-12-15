from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from eshopi_agent.shared.scheduling import due_slots, first_slot
from eshopi_agent.shared.tasks import Frequency, Schedule


def test_interval_uses_elapsed_time_and_original_cursor() -> None:
    zone = ZoneInfo("Europe/Warsaw")
    before = datetime(2026, 3, 29, 1, 30, tzinfo=zone)
    schedule = Schedule(Frequency.INTERVAL, 60)
    cursor = first_slot(schedule, before).next_due
    assert cursor.astimezone(zone).hour == 3
    later = cursor + timedelta(days=365, minutes=5)
    result = due_slots(schedule, cursor, later)
    assert result.due == later - timedelta(minutes=5)
    assert result.next_due == later + timedelta(minutes=55)
    assert due_slots(schedule, cursor, later + timedelta(seconds=1)).due is None


def test_calendar_skips_gap_and_chooses_first_fold() -> None:
    schedule = Schedule(
        Frequency.DAILY, local_time=time(2, 30), time_zone="Europe/Warsaw"
    )
    before = datetime(2026, 3, 28, 1, 30, tzinfo=UTC)
    result = due_slots(schedule, before, before)
    assert result.next_due == datetime(2026, 3, 30, 0, 30, tzinfo=UTC)
    assert result.gap is not None and result.gap.first == datetime(2026, 3, 29, 2, 30)
    before_fold = datetime(2026, 10, 25, 0, 0, tzinfo=UTC)
    fold = first_slot(schedule, before_fold).next_due
    assert fold == datetime(2026, 10, 25, 0, 30, tzinfo=UTC)
    assert due_slots(schedule, fold, fold).next_due == datetime(
        2026, 10, 26, 1, 30, tzinfo=UTC
    )
    assert due_slots(schedule, fold, fold + timedelta(hours=1)).due is None


def test_weekly_local_date_after_long_outage() -> None:
    schedule = Schedule(
        Frequency.WEEKLY, weekday=1, local_time=time(9), time_zone="Europe/Warsaw"
    )
    cursor = datetime(2026, 1, 5, 8, tzinfo=UTC)
    late = datetime(2031, 12, 1, 8, 2, tzinfo=UTC)
    result = due_slots(schedule, cursor, late)
    assert result.due == datetime(2031, 12, 1, 8, tzinfo=UTC)
    assert result.next_due == datetime(2031, 12, 8, 8, tzinfo=UTC)
