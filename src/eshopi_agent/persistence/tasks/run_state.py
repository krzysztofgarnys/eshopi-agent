"""Stage updates to scheduled work in the caller?s transaction."""

from datetime import datetime
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.persistence.tasks.models import (
    GrantRow,
    MissedRow,
    OccurrenceRow,
    TaskRow,
)
from eshopi_agent.shared.scheduling import LocalGap


def update_occurrence_status(
    row: OccurrenceRow,
    status: str,
    now: datetime,
    reason: str | None = None,
    *,
    ready_at: datetime | None = None,
) -> None:
    row.status = status
    row.updated_at = now
    row.reason = reason
    row.claim_token = None
    row.claim_until = None
    row.ready_at = ready_at


def hold_scheduled_task(
    task: TaskRow | None, grant: GrantRow | None, now: datetime, reason: str
) -> None:
    if task is not None and grant is not None:
        task.next_due_at = None
        grant.held_at = now
        grant.hold_reason = reason


def stage_missed_local_time_gap(
    session: AsyncSession, task: TaskRow, grant: GrantRow, gap: LocalGap, now: datetime
) -> None:
    session.add(
        MissedRow(
            id=uuid4(),
            task_id=task.id,
            task_type=task.task_type,
            grant_id=grant.id,
            kind="local_time_gap",
            first_local_slot=gap.first,
            last_local_slot=gap.last,
            time_zone=gap.zone,
            recorded_at=now,
        )
    )
