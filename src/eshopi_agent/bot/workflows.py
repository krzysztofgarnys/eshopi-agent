"""Deterministic Telegram catalog, start and status commands."""

import logging
import re
from datetime import datetime
from hashlib import sha256
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError

from eshopi_agent.bot.task_confirmation import Confirmation, Origin, PreviewReply
from eshopi_agent.bot.task_management import BAD_CONFIRMATION, TaskReply
from eshopi_agent.bot.tools import Intent, Prepared
from eshopi_agent.persistence.workflows.runs import PostgresWorkflowRuns, RunStatus
from eshopi_agent.persistence.workflows.schedules import PostgresWorkflowSchedules
from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.workflows.manual import RUN_WORKFLOW, StartRequest, private_scope
from eshopi_agent.workflows.schedule import (
    PAUSE_WORKFLOW,
    SCHEDULE_WORKFLOW,
    ScheduleRequest,
    cadence_and_assignments,
    schedule_id,
)

LOG = logging.getLogger(__name__)
COMMANDS = frozenset(
    {
        "/workflows",
        "/workflow_run",
        "/workflow_status",
        "/workflow_schedule",
        "/workflow_pause",
    }
)
UNAVAILABLE = "Workflows are unavailable right now."
MISSING_RUN = "That workflow run is unavailable."
_START = re.compile(r"([a-z][a-z0-9-]{0,63})@([1-9][0-9]{0,9})")


def command_name(text: str) -> str:
    fields = text.split(maxsplit=1)
    return fields[0] if fields else ""


def _pages(lines: list[str]) -> TaskReply:
    pages: list[str] = []
    current = ""
    for line in lines:
        if current and len((current + line).encode("utf-16-le")) // 2 >= 3900:
            pages.append(current.rstrip())
            current = ""
        current += line + "\n"
    pages.append(current.rstrip())
    return TaskReply(pages[0], tuple(pages[1:]))


def _date(value: datetime | None) -> str:
    return value.isoformat(timespec="seconds") if value is not None else "—"


def _reason(code: str | None) -> str:
    if code is None:
        return ""
    return (
        f" ({code})"
        if re.fullmatch(r"[a-z][a-z0-9_]{0,39}", code)
        else " (unavailable)"
    )


def _status(run: RunStatus) -> TaskReply:
    lines = [
        f"{run.slug}@{run.revision} · {run.trigger}",
        f"Run {run.run_id} · {run.status}{_reason(run.reason)}",
        f"Created {_date(run.created_at)} · Started {_date(run.started_at)}",
        f"Updated {_date(run.updated_at)} · Finished {_date(run.finished_at)}",
    ]
    if run.status == "review_required":
        lines.append(
            "The outcome needs review. This run will not resend automatically."
        )
    elif run.status == "reconciling":
        lines.append("Checking the previous attempt. No new dispatch is permitted.")
    for step in run.steps:
        lines.append(
            f"{step.step_id} · {step.status}{_reason(step.reason)} · attempts {step.attempt_count}"
        )
        lines.extend(
            f"  #{attempt.number} · {attempt.outcome} · {_date(attempt.started_at)} → {_date(attempt.finished_at)}"
            for attempt in step.attempts
        )
    return _pages(lines)


class WorkflowCommands:
    def __init__(
        self,
        store: PostgresWorkflowRuns,
        confirmation: Confirmation,
        schedules: PostgresWorkflowSchedules | None = None,
    ) -> None:
        self._store = store
        self._confirmation = confirmation
        self._schedules = schedules

    async def command(self, origin: Origin, text: str, update: int | str) -> TaskReply:
        scope = origin.scope
        if not private_scope(scope) or origin.received_at <= 0:
            return TaskReply(UNAVAILABLE)
        fields = text.split(maxsplit=1)
        command = fields[0]
        argument = fields[1] if len(fields) == 2 else ""
        try:
            if command in {"/workflow_schedule", "/workflow_pause"}:
                return await self._schedule_preview(origin, command, argument)
            if command == "/workflows":
                if argument:
                    return TaskReply("Use /workflows to list workflows.")
                workflows = await self._store.catalog(scope)
                if not workflows:
                    return TaskReply("No workflows are available.")
                return _pages(
                    [
                        f"{workflow.slug}@{revision.revision}"
                        + (
                            " (paused schedule)"
                            if revision.paused
                            else " (schedule held for review)"
                            if revision.held
                            else " (scheduled)"
                            if revision.scheduled
                            else ""
                        )
                        + (
                            f" schedule:{revision.task_id} {revision.cadence} {revision.parameters}"
                            if revision.task_id
                            else ""
                        )
                        for workflow in workflows
                        for revision in workflow.revisions
                    ]
                )
            if command == "/workflow_status":
                if not re.fullmatch(r"[0-9a-fA-F-]{36}", argument):
                    return TaskReply("Use /workflow_status <run-id>.")
                try:
                    run_id = UUID(argument)
                except ValueError:
                    return TaskReply("Use /workflow_status <run-id>.")
                run = await self._store.status(scope, run_id)
                return _status(run) if run is not None else TaskReply(MISSING_RUN)
            tokens = argument.split()
            match = _START.fullmatch(tokens[0]) if tokens else None
            if match is None or int(match[2]) > 2**31 - 1:
                return TaskReply("Use /workflow_run <workflow-id>@<revision>.")
            request = await self._store.prepare(
                scope, match[1], int(match[2]), tokens[1:]
            )
            if request is None:
                return TaskReply("That workflow revision is unavailable.")
        except SQLAlchemyError:
            LOG.warning(
                "update=%s actor=%s operation=workflow_read result=unavailable",
                update,
                scope.actor,
            )
            return TaskReply(UNAVAILABLE)
        note = f"One run of {request.slug}@{request.revision}. Private destination: chat {scope.chat}."
        note += request.review_note()
        if not request.actions:
            note += " No protected actions."
        preview = self._confirmation.issue(
            origin,
            Prepared(
                Intent(RUN_WORKFLOW, request.model_dump_json()),
                review_note=note,
            ),
        )
        return TaskReply(
            preview or "Workflow preview unavailable. Request a fresh preview."
        )

    async def _schedule_preview(
        self, origin: Origin, command: str, argument: str
    ) -> TaskReply:
        if self._schedules is None:
            return TaskReply(UNAVAILABLE)
        if command == "/workflow_pause":
            if not re.fullmatch(
                r"[a-z][a-z0-9-]{0,63}|schedule:[a-f0-9-]{36}", argument
            ):
                return TaskReply(
                    "Use /workflow_pause schedule:<uuid> or <workflow-id>."
                )
            request = await self._schedules.prepare_pause(origin.scope, argument)
            if request is None and not argument.startswith("schedule:"):
                choices = await self._schedules.schedule_ids(origin.scope, argument)
                if len(choices) > 1:
                    return _pages(
                        [
                            "Choose a schedule to pause.",
                            *(f"/workflow_pause schedule:{task}" for task in choices),
                        ]
                    )
            operation = PAUSE_WORKFLOW
            note = f"Pause the schedule for {argument} and revoke future dispatch under its current grant."
        else:
            fields = argument.split()
            try:
                task_id = (
                    schedule_id(fields.pop(0))
                    if fields and fields[0].startswith("schedule:")
                    else None
                )
                match = _START.fullmatch(fields.pop(0)) if fields else None
                if match is None or int(match[2]) > 2**31 - 1:
                    raise ValueError
                cadence, assignments = cadence_and_assignments(fields)
            except ValueError:
                return TaskReply(
                    "Use /workflow_schedule <workflow-id>@<revision> with interval <minutes>, "
                    "daily <HH:MM> <IANA-time-zone>, or weekly <weekday> <HH:MM> <IANA-time-zone>."
                )
            request = await self._schedules.prepare_schedule(
                origin.scope, match[1], int(match[2]), cadence, assignments, task_id
            )
            operation = SCHEDULE_WORKFLOW
            note = (
                f"Authorize recurring runs of {match[1]}@{match[2]}. "
                f"{cadence.schedule().label()}. Private destination: chat {origin.scope.chat}."
            )
        if request is None:
            return TaskReply("That workflow schedule is unavailable.")
        if request.start:
            note += request.start.review_note()
        preview = self._confirmation.issue(
            origin,
            Prepared(Intent(operation, request.model_dump_json()), review_note=note),
        )
        return TaskReply(
            preview or "Workflow preview unavailable. Request a fresh preview."
        )

    async def confirm(
        self, scope: Scope, reply: PreviewReply | None, update: int | str
    ) -> TaskReply:
        if reply is None or not private_scope(scope):
            return TaskReply(BAD_CONFIRMATION)
        approval = self._confirmation.authenticate_workflow(scope, reply)
        if approval is None:
            return TaskReply(BAD_CONFIRMATION)
        if approval.intent.operation != RUN_WORKFLOW:
            if self._schedules is None:
                return TaskReply(BAD_CONFIRMATION)
            try:
                schedule = ScheduleRequest.model_validate_json(
                    approval.intent.arguments
                )
            except ValueError:
                return TaskReply(BAD_CONFIRMATION)
            result = await self._schedules.apply(
                scope,
                approval.delivery_key,
                approval.intent.operation,
                schedule,
                preview_fingerprint=sha256(reply.text.encode()).hexdigest(),
            )
            LOG.info(
                "update=%s actor=%s operation=workflow_schedule result=%s",
                update,
                scope.actor,
                result,
            )
            if result == "saved" and not schedule.current.singleton:
                verb = (
                    "paused" if approval.intent.operation == PAUSE_WORKFLOW else "saved"
                )
                return TaskReply(
                    f"Workflow schedule {verb} for schedule:{schedule.proposed_task_id or schedule.current.task_id}."
                )
            if result == "saved":
                return TaskReply(
                    "Workflow schedule paused."
                    if approval.intent.operation == PAUSE_WORKFLOW
                    else "Workflow schedule saved."
                )
            if result == "unverified":
                return TaskReply(
                    "Workflow schedule change could not be verified. Check /workflows."
                )
            return TaskReply(BAD_CONFIRMATION)

        try:
            request = StartRequest.model_validate_json(approval.intent.arguments)
        except ValueError:
            return TaskReply(BAD_CONFIRMATION)
        outcome = await self._store.admit(scope, approval.delivery_key, request)
        LOG.info(
            "update=%s actor=%s operation=workflow_admit result=%s run=%s",
            update,
            scope.actor,
            outcome.outcome,
            outcome.run_id,
        )
        if outcome.run_id is not None:
            message = (
                f"Queued workflow run {outcome.run_id}."
                if outcome.created
                else f"Workflow run {outcome.run_id} was already accepted."
            )
            return TaskReply(f"{message} Use /workflow_status {outcome.run_id}.")
        if outcome.outcome == "unverified":
            return TaskReply(
                "Workflow admission could not be verified. Reply again to the same valid preview to check admission safely."
            )
        return TaskReply(BAD_CONFIRMATION)
