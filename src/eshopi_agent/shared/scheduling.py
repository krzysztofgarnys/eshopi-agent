"""Calculate recurrence slots from an explicit clock, independent of execution."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from eshopi_agent.shared.tasks import Frequency, Schedule

LATE_WINDOW = timedelta(minutes=5)
CALENDAR_PROBES = 8


class InvalidSchedule(ValueError):
    """The saved schedule could not produce a bounded, valid result."""


@dataclass(frozen=True)
class LocalGap:
    first: datetime
    last: datetime
    zone: str


@dataclass(frozen=True)
class Slots:
    next_due: datetime
    due: datetime | None = None
    gap: LocalGap | None = None


def _interval(schedule: Schedule) -> timedelta:
    if schedule.interval_minutes is None or schedule.interval_minutes <= 0:
        raise InvalidSchedule
    return timedelta(minutes=schedule.interval_minutes)


def _calendar(schedule: Schedule, now: datetime, cursor: datetime | None) -> Slots:
    if schedule.local_time is None or schedule.time_zone is None:
        raise InvalidSchedule
    try:
        zone = ZoneInfo(schedule.time_zone)
    except (ValueError, ZoneInfoNotFoundError):
        raise InvalidSchedule from None
    local = now.astimezone(zone)
    day = local.date()
    step = 1
    if schedule.frequency == Frequency.WEEKLY:
        if schedule.weekday is None or not 1 <= schedule.weekday <= 7:
            raise InvalidSchedule
        day -= timedelta(days=(day.isoweekday() - schedule.weekday) % 7)
        step = 7
    elif schedule.frequency != Frequency.DAILY:
        raise InvalidSchedule

    floor = (cursor or now).astimezone(zone).replace(tzinfo=None)
    gaps: list[datetime] = []
    due = None
    for offset in range(-CALENDAR_PROBES, CALENDAR_PROBES + 1):
        wall = datetime.combine(
            day + timedelta(days=offset * step), schedule.local_time
        )
        candidates = [
            wall.replace(tzinfo=zone, fold=fold).astimezone(UTC) for fold in (0, 1)
        ]
        valid = [
            instant
            for instant in candidates
            if instant.astimezone(zone).replace(tzinfo=None) == wall
        ]
        if not valid:
            if wall > floor:
                gaps.append(wall)
            continue
        slot = min(valid)
        if slot > now:
            gap = LocalGap(gaps[0], gaps[-1], schedule.time_zone) if gaps else None
            return Slots(slot, due, gap)
        if cursor is not None and slot >= cursor and now - slot <= LATE_WINDOW:
            due = slot
    raise InvalidSchedule


def first_slot(schedule: Schedule, now: datetime) -> Slots:
    now = now.astimezone(UTC)
    try:
        if schedule.frequency == Frequency.INTERVAL:
            return Slots(now + _interval(schedule))
        return _calendar(schedule, now, None)
    except OverflowError:
        raise InvalidSchedule from None


def due_slots(schedule: Schedule, cursor: datetime, now: datetime) -> Slots:
    cursor, now = cursor.astimezone(UTC), now.astimezone(UTC)
    if cursor > now:
        return Slots(cursor)
    try:
        if schedule.frequency == Frequency.INTERVAL:
            duration = _interval(schedule)
            latest = cursor + ((now - cursor) // duration) * duration
            return Slots(
                latest + duration, latest if now - latest <= LATE_WINDOW else None
            )
        return _calendar(schedule, now, cursor)
    except OverflowError:
        raise InvalidSchedule from None
