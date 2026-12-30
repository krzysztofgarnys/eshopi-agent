"""Validated, signed scheduling arguments and generation references."""

import re
from uuid import UUID

from eshopi_agent.shared.scheduling import StoredSchedule
from eshopi_agent.workflows.definitions import Identifier
from eshopi_agent.workflows.manual import StartRequest
from eshopi_agent.workflows.skills import ContractModel

WORKFLOW = "workflow"
SCHEDULE_WORKFLOW = "schedule_workflow"
PAUSE_WORKFLOW = "pause_workflow"


class ScheduleVersion(ContractModel):
    task_id: UUID | None
    generation: UUID | None
    active: bool


class ScheduleRequest(ContractModel):
    slug: Identifier
    current: ScheduleVersion
    start: StartRequest | None = None
    cadence: StoredSchedule | None = None


def parse_cadence(text: str) -> StoredSchedule:
    fields = text.split()
    if (
        len(fields) == 2
        and fields[0] == "interval"
        and re.fullmatch(r"[1-9][0-9]{0,9}", fields[1])
    ):
        return StoredSchedule(
            frequency="interval",
            interval_minutes=int(fields[1]),
            weekday=None,
            local_time=None,
            time_zone=None,
        )
    if len(fields) == 3 and fields[0] == "daily":
        return StoredSchedule(
            frequency="daily",
            interval_minutes=None,
            weekday=None,
            local_time=fields[1],
            time_zone=fields[2],
        )
    if len(fields) == 4 and fields[0] == "weekly" and re.fullmatch(r"[1-7]", fields[1]):
        return StoredSchedule(
            frequency="weekly",
            interval_minutes=None,
            weekday=int(fields[1]),
            local_time=fields[2],
            time_zone=fields[3],
        )
    raise ValueError("Invalid workflow schedule")
