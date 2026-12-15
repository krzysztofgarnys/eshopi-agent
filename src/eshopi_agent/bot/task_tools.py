"""Task-specific schemas and handlers for the reusable tool executor."""

import re
import unicodedata
from collections.abc import Callable
from datetime import time
from functools import partial
from typing import Annotated, Literal, Self
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, model_validator

from eshopi_agent.bot.tools import (
    Intent,
    Prepared,
    Scope,
    Tool,
    ToolError,
    ToolExecutor,
    ToolRejected,
)
from eshopi_agent.shared.tasks import (
    Change,
    Definition,
    Frequency,
    Outcome,
    OutcomeKind,
    Page,
    ReminderScope,
    Schedule,
    TaskStore,
)

type FrequencyValue = Literal["interval", "daily", "weekly"]
type TaskResult = Outcome | Page
MAX_INT = 2**31 - 1
_BIDI_FORMAT = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)


def _safe_text(value: str) -> bool:
    return all(
        unicodedata.category(char) not in {"Cc", "Cs"} and char not in _BIDI_FORMAT
        for char in value
    )


class StoredCreate(BaseModel, strict=True, extra="forbid", frozen=True):
    name: Annotated[str, Field(min_length=1, max_length=80)]
    reminder_text: Annotated[str, Field(min_length=1, max_length=400)]
    frequency: FrequencyValue
    interval_minutes: Annotated[int, Field(gt=0, le=MAX_INT)] | None
    weekday: Annotated[int, Field(ge=1, le=7)] | None
    local_time: str | None
    time_zone: Annotated[str, Field(min_length=1, max_length=64)] | None

    @model_validator(mode="after")
    def check_definition(self) -> Self:
        for value in (self.name, self.reminder_text):
            if not value.strip() or value != value.strip() or not _safe_text(value):
                raise ValueError("Invalid reminder text")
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
            or not _safe_text(self.time_zone)
        ):
            raise ValueError("Invalid daily or weekly schedule")
        try:
            ZoneInfo(self.time_zone)
        except (ValueError, ZoneInfoNotFoundError, UnicodeError):
            raise ValueError("Invalid IANA time zone") from None
        return self

    def definition(self) -> Definition:
        return Definition(
            self.name,
            self.reminder_text,
            Schedule(
                Frequency(self.frequency),
                self.interval_minutes,
                self.weekday,
                time.fromisoformat(self.local_time)
                if self.local_time is not None
                else None,
                self.time_zone,
            ),
        )


class CreateArgs(BaseModel, strict=True, extra="forbid"):
    name: str | None
    reminder_text: str | None
    frequency: FrequencyValue | None
    interval_value: int | None
    interval_unit: Literal["minutes", "hours"] | None
    weekday: int | None
    local_time: str | None
    time_zone: str | None

    def normalized(self) -> StoredCreate:
        if self.frequency == "interval":
            if self.interval_value is None or self.interval_unit is None:
                raise ValueError("Supply the interval and unit")
            minutes = self.interval_value * (60 if self.interval_unit == "hours" else 1)
        elif self.interval_value is None and self.interval_unit is None:
            minutes = None
        else:
            raise ValueError("A calendar schedule cannot contain an interval")
        return StoredCreate.model_validate(
            {
                "name": self.name.strip() if self.name is not None else None,
                "reminder_text": self.reminder_text.strip()
                if self.reminder_text is not None
                else None,
                "frequency": self.frequency,
                "interval_minutes": minutes,
                "weekday": self.weekday,
                "local_time": self.local_time,
                "time_zone": self.time_zone,
            }
        )


class ListArgs(BaseModel, strict=True, extra="forbid"):
    after_id: UUID | None


class SelectArgs(BaseModel, strict=True, extra="forbid"):
    selector: str | None


class TargetArgs(BaseModel, strict=True, extra="forbid", frozen=True):
    task_id: UUID


def _literal(value: str, text: str) -> bool:
    return (
        re.search(rf"(?<!\w){re.escape(value.casefold())}(?!\w)", text.casefold())
        is not None
    )


def _check_cursor(args: BaseModel, text: str) -> None:
    assert isinstance(args, ListArgs)
    if args.after_id is not None and not _literal(str(args.after_id), text):
        raise ToolRejected(ToolError.CLARIFY)


async def _prepare_create(scope: Scope, args: BaseModel, text: str) -> Prepared:
    assert isinstance(args, CreateArgs)
    try:
        normalized = args.normalized()
    except ValueError:
        raise ToolRejected(ToolError.CLARIFY) from None
    return Prepared(Intent("create_task", normalized.model_dump_json()))


async def _prepare_change(
    store: TaskStore, change: Change, scope: Scope, args: BaseModel, text: str
) -> Prepared:
    assert isinstance(args, SelectArgs)
    selector = (args.selector or "").strip()
    if not selector or not _literal(selector, text):
        raise ToolRejected(ToolError.CLARIFY)
    try:
        target: UUID | str = UUID(selector)
    except ValueError:
        target = selector
    task = await store.resolve(scope.actor, target)
    if isinstance(task, Outcome):
        error = (
            ToolError.MISSING if task.kind == OutcomeKind.MISSING else ToolError.CLARIFY
        )
        raise ToolRejected(error)
    return Prepared(
        Intent(change.value, TargetArgs(task_id=task.id).model_dump_json()),
        task.definition.name,
        (
            f"Schedule: {task.definition.schedule.label()}. Reminder: {task.definition.reminder_text}"
            if change == Change.RESUME
            else None
        ),
    )


async def _create(
    store: TaskStore, scope: Scope, args: BaseModel, key: str
) -> TaskResult:
    assert isinstance(args, StoredCreate)
    return await store.create(
        scope.actor,
        key,
        args.definition(),
        scope=ReminderScope(scope.actor, scope.bot, scope.chat),
    )


async def _list(
    store: TaskStore, scope: Scope, args: BaseModel, key: str
) -> TaskResult:
    assert isinstance(args, ListArgs)
    return await store.list(scope.actor, args.after_id)


async def _change(
    store: TaskStore, change: Change, scope: Scope, args: BaseModel, key: str
) -> TaskResult:
    assert isinstance(args, TargetArgs)
    if change == Change.RESUME:
        return await store.change(
            scope.actor,
            key,
            args.task_id,
            change,
            scope=ReminderScope(scope.actor, scope.bot, scope.chat),
        )
    return await store.change(scope.actor, key, args.task_id, change)


def registry(
    store: TaskStore, authorize: Callable[[Scope, str], bool]
) -> ToolExecutor[TaskResult]:
    entries: list[Tool[TaskResult]] = [
        Tool(
            "create_task",
            "Propose a new reminder. Use null for missing or inapplicable arguments."
            " Interval uses a positive whole number of minutes or hours. Daily/weekly"
            " use HH:MM and an explicit IANA zone; weekly also uses ISO weekday 1–7.",
            CreateArgs,
            partial(_create, store),
            StoredCreate,
            _prepare_create,
        ),
        Tool(
            "list_tasks",
            "List reminders. Use null unless the message specifies a cursor UUID.",
            ListArgs,
            partial(_list, store),
            check_source=_check_cursor,
        ),
    ]
    for change in Change:
        entries.append(
            Tool(
                change.value,
                f"Propose {change.name.lower()} for one reminder. Pass its exact name or UUID"
                " from the message; use null if clarification is needed.",
                SelectArgs,
                partial(_change, store, change),
                TargetArgs,
                partial(_prepare_change, store, change),
            )
        )
    return ToolExecutor(entries, authorize)
