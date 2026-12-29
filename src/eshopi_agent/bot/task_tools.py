"""Task-specific schemas and handlers for the reusable tool executor."""

import re
import unicodedata
from collections.abc import Callable
from datetime import time
from functools import partial
from typing import Annotated, Literal, Self
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator

from eshopi_agent.bot.capabilities import Capability, tool_capability
from eshopi_agent.bot.smtp_email_tools import SEND, STATUS, OutboundQueue, smtp_tools
from eshopi_agent.bot.tools import (
    Intent,
    Prepared,
    Scope,
    Tool,
    ToolError,
    ToolExecutor,
    ToolRejected,
)
from eshopi_agent.persistence.email.outbound_queue import QueueResult, StatusResult
from eshopi_agent.shared.tasks import (
    Change,
    Definition,
    EmailAccountInventory,
    EmailAccountListing,
    EmailAccountLookup,
    EmailClassificationControl,
    EmailTarget,
    Frequency,
    Outcome,
    OutcomeKind,
    ReminderScope,
    Schedule,
    Task,
    TaskStore,
)

type FrequencyValue = Literal["interval", "daily", "weekly"]
type IntervalUnit = Literal["minute", "minutes", "hour", "hours"]
type TaskResult = (
    Outcome | tuple[Task, ...] | EmailAccountListing | QueueResult | StatusResult
)
MAX_INT = 2**31 - 1
INTERVAL_INSTRUCTIONS = (
    "For an interval, set frequency to interval and use a positive whole number. "
    "For 'every minute', set interval_value to 1 and interval_unit to minutes. "
    "For 'every hour', set interval_value to 1 and interval_unit to hours. "
    "Do not fill in a quantity or unit unless the request states it. "
    "Set unused schedule fields to null."
)
_INTERVAL_PHRASE = re.compile(
    r""""[^"\r\n]*"|(?<!\w)'[^'\r\n]*'(?!\w)|“[^”\r\n]*”|‘[^’\r\n]*’|"""
    r"\bevery[ \t]+(?:([+-]?[0-9]+(?:[.,][0-9]+)?)[ \t]+)?(minutes?|hours?)\b",
    re.IGNORECASE,
)
_DIRECT_REQUEST = re.compile(
    r"^\s*(?:please\s+)?(?:monitor|create|add|remind)\b", re.IGNORECASE
)
_INCOMPLETE_INTERVAL = re.compile(
    r"\bevery(?:[ \t]+[+-]?[0-9]+)?[. !\t]*$", re.IGNORECASE
)
_BIDI_FORMAT = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)


def _safe_text(value: str) -> bool:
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
            or not _safe_text(self.time_zone)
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


class StoredCreate(StoredSchedule, frozen=True):
    name: Annotated[str, Field(min_length=1, max_length=80)]
    reminder_text: Annotated[str, Field(min_length=1, max_length=400)]

    @field_validator("name", "reminder_text")
    @classmethod
    def check_text(cls, value: str) -> str:
        if not value or value != value.strip() or not _safe_text(value):
            raise ValueError("Invalid task text")
        return value

    def definition(self) -> Definition:
        return Definition(self.name, self.reminder_text, self.schedule())


class ScheduleArgs(BaseModel, strict=True, extra="forbid"):
    frequency: FrequencyValue | None
    interval_value: int | None
    interval_unit: IntervalUnit | None
    weekday: int | None
    local_time: str | None
    time_zone: str | None

    def schedule_values(self, source: str = "") -> dict[str, int | str | None]:
        frequency = self.frequency
        value = self.interval_value
        unit = (
            self.interval_unit.rstrip("s") if self.interval_unit is not None else None
        )
        explicit = _explicit_interval(source)
        if explicit is not None:
            explicit_value, explicit_unit = explicit
            if (
                frequency not in (None, "interval")
                or value not in (None, explicit_value)
                or unit not in (None, explicit_unit)
            ):
                raise ValueError(
                    "The proposed schedule conflicts with the written interval"
                )
            frequency, value, unit = "interval", explicit_value, explicit_unit
        if frequency == "interval":
            if value is None or unit is None:
                raise ValueError("Supply the interval and unit")
            minutes = value * (60 if unit == "hour" else 1)
        elif value is None and unit is None:
            minutes = None
        else:
            raise ValueError("A calendar schedule cannot contain an interval")
        return {
            "frequency": frequency,
            "interval_minutes": minutes,
            "weekday": self.weekday,
            "local_time": self.local_time,
            "time_zone": self.time_zone,
        }


def _explicit_interval(source: str) -> tuple[int, str] | None:
    # Only use a written cadence at the end of a direct request as fallback evidence.
    if not _DIRECT_REQUEST.match(source):
        return None
    matches = [
        match for match in _INTERVAL_PHRASE.finditer(source) if match[2] is not None
    ]
    if len(matches) > 1:
        raise ValueError("Specify one interval")
    if _INCOMPLETE_INTERVAL.search(source):
        raise ValueError("Supply the interval quantity and unit")
    if not matches or source[matches[0].end() :].strip() not in ("", ".", "!"):
        return None
    quantity, unit = matches[0].groups()
    unit = unit.lower()
    if quantity is None and unit.endswith("s"):
        raise ValueError("Supply the interval quantity")
    value = int(quantity) if quantity is not None else 1
    return value, unit.rstrip("s")


class CreateArgs(ScheduleArgs):
    name: str | None
    reminder_text: str | None

    def normalized(self, source: str = "") -> StoredCreate:
        return StoredCreate.model_validate(
            {
                **self.schedule_values(source),
                "name": self.name.strip() if self.name is not None else None,
                "reminder_text": self.reminder_text.strip()
                if self.reminder_text is not None
                else None,
            }
        )


class EmailCreateArgs(ScheduleArgs):
    account: str | None


class StoredEmailTarget(BaseModel, strict=True, extra="forbid", frozen=True):
    id: UUID
    alias: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")]
    generation: Annotated[int, Field(gt=0)]
    reset_uidvalidity: Annotated[int, Field(gt=0, le=2**32 - 1)] | None = None

    @classmethod
    def from_target(cls, target: EmailTarget) -> Self:
        return cls(
            id=target.id,
            alias=target.alias,
            generation=target.generation,
            reset_uidvalidity=target.reset_uidvalidity,
        )

    def target(self) -> EmailTarget:
        return EmailTarget(self.id, self.alias, self.generation, self.reset_uidvalidity)


class StoredEmailMonitor(StoredSchedule, frozen=True):
    email: StoredEmailTarget


class ListArgs(BaseModel, strict=True, extra="forbid"):
    pass


class SelectArgs(BaseModel, strict=True, extra="forbid"):
    selector: str | None


class AmbiguousTaskChange(Exception):
    def __init__(self, change: Change, tasks: tuple[Task, ...]) -> None:
        super().__init__("Task name matches multiple tasks")
        self.change = change
        self.tasks = tasks


class TargetArgs(BaseModel, strict=True, extra="forbid", frozen=True):
    task_id: UUID
    email: StoredEmailTarget | None = None


def _literal(value: str, text: str) -> bool:
    return (
        re.search(rf"(?<!\w){re.escape(value.casefold())}(?!\w)", text.casefold())
        is not None
    )


async def _prepare_create(scope: Scope, args: BaseModel, text: str) -> Prepared:
    assert isinstance(args, CreateArgs)
    try:
        normalized = args.normalized(text)
    except ValidationError as error:
        if any(
            item["loc"] in (("name",), ("reminder_text",))
            for item in error.errors(include_input=False)
        ):
            raise ToolRejected(ToolError.CLARIFY) from None
        raise ToolRejected(ToolError.SCHEDULE) from None
    except ValueError:
        raise ToolRejected(ToolError.SCHEDULE) from None
    return Prepared(Intent("create_task", normalized.model_dump_json()))


async def _prepare_email(
    store: TaskStore, scope: Scope, args: BaseModel, text: str
) -> Prepared:
    assert isinstance(args, EmailCreateArgs)
    alias = (args.account or "").strip()
    if (
        not alias
        or not _literal(alias, text)
        or not isinstance(store, EmailAccountLookup)
    ):
        raise ToolRejected(ToolError.ACCOUNT)
    account = await store.email_account(alias)
    if account is None:
        raise ToolRejected(ToolError.ACCOUNT)
    try:
        normalized = StoredEmailMonitor.model_validate(
            {
                **args.schedule_values(text),
                "email": StoredEmailTarget.from_target(account),
            }
        )
    except ValueError:
        raise ToolRejected(ToolError.SCHEDULE) from None
    return Prepared(
        Intent("create_email_monitor", normalized.model_dump_json()),
        account.alias,
        f"Schedule: {normalized.schedule().label()}. Start with new arrivals after the first check.",
    )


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
    if isinstance(task, tuple):
        raise AmbiguousTaskChange(change, task)
    if isinstance(task, Outcome):
        error = (
            ToolError.MISSING if task.kind == OutcomeKind.MISSING else ToolError.CLARIFY
        )
        raise ToolRejected(error)
    email = task.definition.email
    target_args = TargetArgs(task_id=task.id)
    note = None
    if change == Change.RESUME:
        if email is None:
            note = f"Schedule: {task.definition.schedule.label()}. Reminder: {task.definition.reminder_text}"
        else:
            target_args = TargetArgs(
                task_id=task.id, email=StoredEmailTarget.from_target(email)
            )
            if email.reset_uidvalidity is not None:
                policy = (
                    "Reset the changed inbox baseline and skip mail already present."
                )
            elif task.hold_reason in {
                "delivery_unknown",
                "dispatch_expired",
                "retry_exhausted",
                "rejected",
            }:
                policy = "Keep the saved mailbox boundary and authorize future alerts without replaying the closed batch."
            else:
                policy = (
                    "Keep saved progress. Mail received while paused may be reported."
                )
            note = f"Schedule: {task.definition.schedule.label()}. {policy}"
    return Prepared(
        Intent(change.value, target_args.model_dump_json()), task.definition.name, note
    )


async def _create_email(
    store: TaskStore, scope: Scope, args: BaseModel, key: str
) -> TaskResult:
    assert isinstance(args, StoredEmailMonitor)
    account = args.email.target()
    return await store.create(
        scope.actor,
        key,
        Definition(account.alias, "", args.schedule(), account),
        scope=ReminderScope(scope.actor, scope.bot, scope.chat, account),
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
    return await store.list(scope.actor)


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
            scope=ReminderScope(
                scope.actor,
                scope.bot,
                scope.chat,
                args.email.target() if args.email else None,
            ),
        )
    return await store.change(scope.actor, key, args.task_id, change)


async def _list_email_accounts(
    store: EmailAccountInventory, scope: Scope, args: BaseModel, key: str
) -> EmailAccountListing:
    return await store.list_email_accounts(
        ReminderScope(scope.actor, scope.bot, scope.chat)
    )


class ClassificationArgs(BaseModel, strict=True, extra="forbid", frozen=True):
    task_id: UUID
    grant_id: UUID
    email: StoredEmailTarget


async def _prepare_classification(
    store: TaskStore,
    enabled: bool,
    scope: Scope,
    args: BaseModel,
    text: str,
) -> Prepared:
    assert isinstance(args, SelectArgs)
    alias = (args.selector or "").strip().lower()
    verb = "enable" if enabled else "disable"
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", alias) or not re.fullmatch(
        rf"(?:please\s+)?{verb}\s+ai\s+classification\s+for\s+{re.escape(alias)}[.!]?",
        text.strip(),
        re.IGNORECASE,
    ):
        raise ToolRejected(ToolError.CLARIFY)
    task = await store.resolve(scope.actor, alias)
    if not isinstance(task, Task) or task.grant_id is None:
        raise ToolRejected(ToolError.ACCOUNT)
    email = task.definition.email
    if email is None or email.alias != alias:
        raise ToolRejected(ToolError.ACCOUNT)
    note = (
        "Authorize bounded INBOX subject and plain-text body for external AI processing. "
        "Send category counts and AI summaries for Important and Requires response to this private chat."
        if enabled
        else "Stop AI classification. Keep read-only INBOX monitoring and count-only alerts in this private chat."
    )
    target = ClassificationArgs(
        task_id=task.id,
        grant_id=task.grant_id,
        email=StoredEmailTarget.from_target(email),
    )
    return Prepared(
        Intent(f"{verb}_email_classification", target.model_dump_json()), alias, note
    )


async def _set_classification(
    store: EmailClassificationControl,
    enabled: bool,
    scope: Scope,
    args: BaseModel,
    key: str,
) -> TaskResult:
    assert isinstance(args, ClassificationArgs)
    return await store.set_classification(
        scope.actor,
        key,
        args.task_id,
        args.grant_id,
        enabled,
        ReminderScope(scope.actor, scope.bot, scope.chat, args.email.target()),
    )


def registry(
    store: TaskStore,
    authorize: Callable[[Scope, str], bool],
    classification_enabled: bool = False,
    outbound: OutboundQueue | None = None,
) -> ToolExecutor[TaskResult]:
    entries: list[Tool[TaskResult]] = [
        Tool(
            "create_task",
            "Propose a new reminder. Use null for missing or inapplicable arguments. "
            + INTERVAL_INSTRUCTIONS
            + " Daily/weekly"
            " use HH:MM and an explicit IANA zone; weekly also uses ISO weekday 1–7.",
            CreateArgs,
            partial(_create, store),
            StoredCreate,
            _prepare_create,
        ),
        Tool(
            "list_tasks",
            "List all saved reminders and email monitors, including paused and held tasks. Takes no arguments.",
            ListArgs,
            partial(_list, store),
        ),
    ]
    unavailable: list[Capability] = []
    inventory_name = "list_email_accounts"
    if isinstance(store, EmailAccountInventory):
        entries.append(
            Tool(
                inventory_name,
                "List all registered email accounts, including disabled accounts and those without monitors. "
                "Use for requests such as 'List email accounts' or 'Pokaż konta e-mail'. "
                "Takes no arguments and requires no confirmation. Never request credentials.",
                ListArgs,
                partial(_list_email_accounts, store),
            )
        )
    else:
        unavailable.append(
            tool_capability(inventory_name, configured=False, approval_required=False)
        )
    monitor_name = "create_email_monitor"
    if isinstance(store, EmailAccountLookup):
        entries.append(
            Tool(
                monitor_name,
                "Propose read-only INBOX monitoring for an exact previously provisioned account alias. "
                "Never ask for login details. Use null for missing or inapplicable arguments. "
                + INTERVAL_INSTRUCTIONS
                + " Use HH:MM and an explicit IANA zone for calendar schedules.",
                EmailCreateArgs,
                partial(_create_email, store),
                StoredEmailMonitor,
                partial(_prepare_email, store),
            )
        )
    else:
        unavailable.append(
            tool_capability(monitor_name, configured=False, approval_required=True)
        )
    for enabled, verb in ((True, "enable"), (False, "disable")):
        name = f"{verb}_email_classification"
        if not isinstance(store, EmailClassificationControl) or (
            enabled and not classification_enabled
        ):
            unavailable.append(
                tool_capability(name, configured=False, approval_required=True)
            )
            continue
        entries.append(
            Tool(
                name,
                f"Propose an explicit '{verb} AI classification for <alias>' request. Pass the exact alias as selector.",
                SelectArgs,
                partial(_set_classification, store, enabled),
                ClassificationArgs,
                partial(_prepare_classification, store, enabled),
            )
        )
    for change in Change:
        entries.append(
            Tool(
                change.value,
                f"Propose {change.name.lower()} for one saved task. Pass its exact name or UUID"
                " from the message; use null if clarification is needed.",
                SelectArgs,
                partial(_change, store, change),
                TargetArgs,
                partial(_prepare_change, store, change),
            )
        )
    if outbound is not None:
        entries.extend(smtp_tools(outbound))
    else:
        unavailable.extend(
            (
                tool_capability(SEND, configured=False, approval_required=True),
                tool_capability(STATUS, configured=False, approval_required=False),
            )
        )
    return ToolExecutor(entries, authorize, unavailable_capabilities=tuple(unavailable))
