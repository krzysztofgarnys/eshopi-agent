"""Shared state changes for recorded scheduled work."""

from datetime import datetime

from eshopi_agent.shared.rows import GrantRow, OccurrenceRow, TaskRow


def transition(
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


def hold(
    task: TaskRow | None, grant: GrantRow | None, now: datetime, reason: str
) -> None:
    if task is not None and grant is not None:
        task.next_due_at = None
        grant.held_at = now
        grant.hold_reason = reason
