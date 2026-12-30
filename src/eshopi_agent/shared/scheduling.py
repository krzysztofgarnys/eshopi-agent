"""Calculate recurrence slots from an explicit clock, independent of execution."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, model_validator

from eshopi_agent.shared.tasks import Frequency, Schedule

type FrequencyValue = Literal["interval", "daily", "weekly"]
MAX_INT = 2**31 - 1


_BIDI_FORMAT = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)


def safe_schedule_text(value: str) -> bool:
    return all(
        unicodedata.category(char) not in {"Cc", "Cs"} and char not in _BIDI_FORMAT
        for char in value
    )


class StoredSchedule(BaseModel, strict=True, extra="forbid", frozen=True):
    frequency: FrequencyValue
    interval_minutes: Annotated[int, Field(gt=0, le=MAX_INT)] | None
    weekday: Annotated[int, Field(ge=1, le=7)] | None
    local_time: str | None
    time_zone: Annotated[str, Field(min_length=1, max_length=64)] | None

    @model_validator(mode="after")
    def check_schedule(self) -> Self:
        if self.frequency == "interval":
            if self.interval_minutes is None or any(
                value is not None
                for value in (self.weekday, self.local_time, self.time_zone)
            ):
                raise ValueError("Interval requires minutes only")
            return self
        if (
            self.interval_minutes is not None
            or (self.frequency == "weekly") != (self.weekday is not None)
            or self.local_time is None
            or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", self.local_time)
            or self.time_zone is None
            or not safe_schedule_text(self.time_zone)
        ):
            raise ValueError("Invalid daily or weekly schedule")
        try:
            ZoneInfo(self.time_zone)
        except (ValueError, ZoneInfoNotFoundError, UnicodeError):
            raise ValueError("Invalid IANA time zone") from None
        return self

    def schedule(self) -> Schedule:
        return Schedule(
            Frequency(self.frequency),
            self.interval_minutes,
            self.weekday,
            time.fromisoformat(self.local_time)
            if self.local_time is not None
            else None,
            self.time_zone,
        )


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
