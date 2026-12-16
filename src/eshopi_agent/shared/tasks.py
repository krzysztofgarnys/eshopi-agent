"""Reminder definitions and the persistence boundary."""

from dataclasses import dataclass, field
from datetime import time
from enum import StrEnum
from typing import Protocol, runtime_checkable
from uuid import UUID

REMINDER = "reminder"
EMAIL_MONITOR = "email_monitor"
READ_AND_NOTIFY = "email_read_notify"
CLASSIFY_AND_NOTIFY = "email_classify_notify"
CLASSIFICATION_ENABLED = "ESHOPI_EMAIL_CLASSIFICATION_ENABLED"


class Frequency(StrEnum):
    INTERVAL = "interval"
    DAILY = "daily"
    WEEKLY = "weekly"


class State(StrEnum):
    ENABLED = "enabled"
    PAUSED = "paused"


class DeliveryState(StrEnum):
    UNAUTHORIZED = "unauthorized"
    AUTHORIZED = "authorized"
    HELD = "held for review"


@dataclass(frozen=True)
class EmailTarget:
    id: UUID
    alias: str
    generation: int
    reset_uidvalidity: int | None = None


@runtime_checkable
class EmailAccountLookup(Protocol):
    async def email_account(self, alias: str) -> EmailTarget | None: ...


@dataclass(frozen=True)
class ReminderScope:
    actor: int
    bot: int
    chat: int
    email: EmailTarget | None = None


@dataclass(frozen=True)
class Schedule:
    frequency: Frequency
    interval_minutes: int | None = None
    weekday: int | None = None
    local_time: time | None = None
    time_zone: str | None = None

    def label(self) -> str:
        if self.frequency == Frequency.INTERVAL:
            return f"Every {self.interval_minutes} min"
        assert self.local_time is not None
        clock = self.local_time.isoformat(timespec="minutes")
        if self.frequency == Frequency.DAILY:
            return f"Daily {clock} {self.time_zone}"
        assert self.weekday is not None
        day = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")[self.weekday - 1]
        return f"{day} {clock} {self.time_zone}"


@dataclass(frozen=True)
class Definition:
    name: str = field(repr=False)
    reminder_text: str = field(repr=False)
    schedule: Schedule
    email: EmailTarget | None = None


@dataclass(frozen=True)
class Task:
    id: UUID
    definition: Definition
    state: State
    delivery: DeliveryState = DeliveryState.UNAUTHORIZED
    hold_reason: str | None = None
    grant_id: UUID | None = None
    classification: bool = False


@dataclass(frozen=True)
class EmailMonitorView:
    name: str
    schedule: Schedule
    state: State
    classification: bool
    delivery: DeliveryState
    reauthorization_required: bool


@dataclass(frozen=True)
class EmailAccountView:
    alias: str
    host: str
    port: int
    enabled: bool
    monitors: tuple[EmailMonitorView, ...]


@dataclass(frozen=True)
class EmailAccountListing:
    accounts: tuple[EmailAccountView, ...]


@runtime_checkable
class EmailAccountInventory(Protocol):
    async def list_email_accounts(
        self, scope: ReminderScope
    ) -> EmailAccountListing: ...


class Change(StrEnum):
    PAUSE = "pause_task"
    RESUME = "resume_task"
    DELETE = "delete_task"

    def state(self) -> State | None:
        return {
            self.PAUSE: State.PAUSED,
            self.RESUME: State.ENABLED,
            self.DELETE: None,
        }[self]


class OutcomeKind(StrEnum):
    CREATED = "created"
    UPDATED = "updated"
    ALREADY_IN_STATE = "already_in_state"
    DELETED = "deleted"
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"
    ALREADY_PROCESSED = "already_processed"
    UNAVAILABLE = "unavailable"
    UNCERTAIN = "uncertain"
    CONFLICT = "conflict"
    SCOPE_CHANGED = "scope_changed"


@dataclass(frozen=True)
class Outcome:
    kind: OutcomeKind
    task_id: UUID | None = None
    state: State | None = None
    delivery: DeliveryState | None = None


class StoreUnavailable(Exception):
    """Storage could not complete a read."""


class TaskStore(Protocol):
    async def has_receipt(self, key: str) -> bool: ...
    async def list(self, owner: int) -> tuple[Task, ...]: ...
    async def resolve(
        self, owner: int, selector: UUID | str
    ) -> Task | tuple[Task, ...] | Outcome: ...
    async def create(
        self,
        owner: int,
        key: str,
        definition: Definition,
        *,
        scope: ReminderScope | None = None,
    ) -> Outcome: ...
    async def change(
        self,
        owner: int,
        key: str,
        target: UUID,
        change: Change,
        *,
        scope: ReminderScope | None = None,
    ) -> Outcome: ...


@runtime_checkable
class EmailClassificationControl(Protocol):
    async def set_classification(
        self,
        owner: int,
        key: str,
        target: UUID,
        grant_id: UUID,
        enabled: bool,
        scope: ReminderScope,
    ) -> Outcome: ...
