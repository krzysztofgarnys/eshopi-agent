"""Read-only interpretation and explicit confirmation of Telegram task changes."""

import json
import logging
import re
from asyncio import timeout
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import groupby

from eshopi_agent.bot.conversation import MAX_TEXT_LENGTH, TOO_LONG
from eshopi_agent.bot.llm import (
    FunctionProposer,
    GenerationFailure,
    GenerationRequest,
    TextMessage,
)
from eshopi_agent.bot.task_confirmation import (
    PREVIEW_MARKER,
    Confirmation,
    Origin,
    PreviewReply,
)
from eshopi_agent.bot.task_tools import INTERVAL_INSTRUCTIONS, registry
from eshopi_agent.bot.tools import Prepared, Scope, ToolError, ToolRejected
from eshopi_agent.shared.tasks import (
    Outcome,
    OutcomeKind,
    StoreUnavailable,
    Task,
    TaskStore,
)

LOG = logging.getLogger("eshopi_agent.task_management")
INSTRUCTIONS = (
    "Interpret one private request to manage reminders or email monitors. Never propose a mutation for questions,"
    " negations, quoted examples, ambiguous requests, or multiple intents. Only use the declared"
    " functions. Preserve user-supplied reminder text and names. Do not invent missing fields,"
    " time zones or targets. Use null for missing or inapplicable arguments."
    " Use only a user-supplied provisioned email account alias. Never request credentials."
    " For unsupported schedules or requests, return no function call. "
    + INTERVAL_INSTRUCTIONS
)
SCHEDULE_GUIDANCE = (
    "Specify one schedule. For intervals, use a positive whole number of minutes or hours, "
    "such as 'every minute' or 'every 2 hours'. For daily or weekly schedules, include a "
    "local time and IANA time zone. Weekly schedules also need a weekday."
)
ACCOUNT_GUIDANCE = "Use the exact alias of an enabled, provisioned email account."
GUIDANCE = (
    "Please send one complete task request. For example, create a reminder named Stock check"
    " with text Count shelves every 2 hours. Daily and weekly reminders need a local time"
    " and time zone; weekly also needs a weekday. For an existing task, include its exact"
    " name or ID. For email monitoring, provide the provisioned account alias and schedule."
)
UNAVAILABLE = "Task management is unavailable right now."
BAD_CONFIRMATION = (
    "That confirmation is invalid, expired, or already used. Request a fresh preview."
)
STATE_NOTE = "Configuration and delivery authorization describe saved state."
LIST_MESSAGE_LIMIT = 4096


@dataclass(frozen=True)
class TaskReply:
    text: str = field(repr=False)
    followups: tuple[str, ...] = field(default=(), repr=False)


def _wire_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _task_entry(task: Task) -> str:
    definition = task.definition
    detail = f"Reminder: {definition.reminder_text}"
    if definition.email is not None:
        mode = "AI classification" if task.classification else "count-only"
        detail = f"Email monitor: {definition.email.alias} (INBOX, {mode})"
        hold = {
            "email_account_revoked": "Account authorization changed.",
            "email_credentials": "Check the worker credential for this account.",
            "email_tls": "Check the IMAP certificate and endpoint.",
            "email_protocol": "Check the mailbox and supported IMAP responses.",
            "classification_unavailable": "Check the worker classification configuration.",
            "email_namespace": "Confirm an inbox baseline reset to resume.",
            "delivery_unknown": "Review the unresolved Telegram send.",
            "dispatch_expired": "Review the unresolved Telegram send.",
            "rejected": "Review the Telegram rejection.",
            "retry_exhausted": "Review the Telegram retry failure.",
        }.get(task.hold_reason or "")
        if hold:
            detail += f"\nAttention: {hold}"
    return (
        f"Name: {definition.name}\nID: {task.id}\n"
        f"Schedule: {definition.schedule.label()}\nStatus: {task.state.value}\n"
        f"Delivery: {task.delivery.value}\n{detail}"
    )


def _render_listing(tasks: tuple[Task, ...]) -> tuple[str, ...]:
    if not tasks:
        return (f"No reminders or email monitors.\n\n{STATE_NOTE}",)

    messages: list[str] = []
    current = ""
    footer = f"\n\n{STATE_NOTE}"
    for email, group in groupby(
        tasks, key=lambda task: task.definition.email is not None
    ):
        heading = "Email monitors" if email else "Reminders"
        prefix = f"{heading}\n\n"
        for task in group:
            entry = _task_entry(task)
            candidate = f"{current}\n\n{prefix}{entry}" if current else prefix + entry
            if _wire_length(candidate + footer) > LIST_MESSAGE_LIMIT:
                messages.append(current + footer)
                current = f"{heading}\n\n{entry}"
            else:
                current = candidate
            prefix = ""
    messages.append(current + footer)
    return tuple(messages)


def _render(result: Outcome) -> str:
    if result.kind in (
        OutcomeKind.CREATED,
        OutcomeKind.UPDATED,
        OutcomeKind.ALREADY_IN_STATE,
    ):
        assert result.state is not None
        verb = {
            OutcomeKind.CREATED: "Saved",
            OutcomeKind.UPDATED: "Updated",
            OutcomeKind.ALREADY_IN_STATE: "Already in that state",
        }[result.kind]
        delivery = (
            f" Delivery: {result.delivery.value}."
            if result.delivery is not None
            else ""
        )
        return f"{verb}: {result.task_id} ({result.state.value}).{delivery}\n\n{STATE_NOTE}"
    if result.kind == OutcomeKind.DELETED:
        return f"Deleted: {result.task_id}.\n\n{STATE_NOTE}"
    return {
        OutcomeKind.MISSING: "That task no longer exists.",
        OutcomeKind.AMBIGUOUS: GUIDANCE,
        OutcomeKind.ALREADY_PROCESSED: "This request was already processed. List tasks to check the saved state.",
        OutcomeKind.UNAVAILABLE: "The change could not be saved. Request a new preview to try again.",
        OutcomeKind.UNCERTAIN: "I could not verify the outcome. List tasks before requesting another change.",
        OutcomeKind.CONFLICT: "This account already has an enabled monitor or a send is still settling. List tasks before trying again.",
        OutcomeKind.SCOPE_CHANGED: "The account or inbox authorization changed. Request a fresh preview.",
    }[result.kind]


class TaskManagement:
    def __init__(
        self,
        authorized_user: int,
        bot_id: int,
        proposer: FunctionProposer,
        store: TaskStore,
        secrets: tuple[str, ...],
        clock: Callable[[], float] | None = None,
        classification_enabled: bool = False,
    ) -> None:
        self._authorized_user = authorized_user
        self._bot_id = bot_id
        self._proposer = proposer
        self._store = store
        self._tools = registry(store, self._allowed, classification_enabled)
        self._secrets = tuple(secret for secret in secrets if secret)
        self._confirmation = Confirmation() if clock is None else Confirmation(clock)

    def _allowed(self, scope: Scope, operation: str) -> bool:
        return (
            scope.actor == self._authorized_user
            and scope.bot == self._bot_id
            and scope.chat > 0
        )

    def _protected(self, text: str) -> bool:
        return PREVIEW_MARKER in text or any(secret in text for secret in self._secrets)

    def _arguments_protected(self, arguments: str) -> bool:
        def inspect(value: object) -> bool:
            if isinstance(value, str):
                return self._protected(value)
            if isinstance(value, dict):
                return any(inspect(key) or inspect(item) for key, item in value.items())
            if isinstance(value, list):
                return any(map(inspect, value))
            return False

        try:
            return inspect(json.loads(arguments))
        except (ValueError, RecursionError):
            return True

    def _reply(self, text: str, *followups: str) -> TaskReply:
        if any(self._protected(message) for message in (text, *followups)):
            return TaskReply(UNAVAILABLE)
        return TaskReply(text, followups)

    @staticmethod
    def _audit(
        scope: Scope, update: int | str, operation: str, result: str, key: str = ""
    ) -> None:
        # The trusted delivery key and update ID correlate the two separate Telegram turns.
        LOG.info(
            "update=%s actor=%s operation=%s result=%s proposal=%s",
            update,
            scope.actor,
            operation,
            result,
            key.rsplit(":", 1)[-1],
        )

    @staticmethod
    def _valid_origin(origin: Origin) -> bool:
        scope = origin.scope
        match = re.fullmatch(
            rf"telegram:{scope.bot}:{scope.chat}:([1-9][0-9]{{0,18}})",
            origin.delivery_key,
        )
        return (
            match is not None
            and int(match.group(1)) <= 2**63 - 1
            and origin.received_at > 0
        )

    async def propose(self, origin: Origin, text: str, update: int | str) -> TaskReply:
        scope = origin.scope
        if not self._allowed(scope, "interpret") or not self._valid_origin(origin):
            self._audit(scope, update, "interpret", "denied")
            return TaskReply(UNAVAILABLE)
        key = origin.delivery_key
        self._audit(scope, update, "interpret", "authorized", key)
        if len(text) > MAX_TEXT_LENGTH:
            return TaskReply(TOO_LONG)
        if not text.strip() or self._protected(text):
            self._audit(scope, update, "interpret", "invalid_input", key)
            return TaskReply(UNAVAILABLE)
        request = GenerationRequest(INSTRUCTIONS, (TextMessage("user", text),))
        try:
            async with timeout(request.deadline_seconds):
                proposal = await self._proposer.propose(
                    request, self._tools.definitions()
                )
        except TimeoutError:
            proposal = GenerationFailure.TIMEOUT
        if proposal is None:
            self._audit(scope, update, "interpret", "clarification_needed", key)
            return TaskReply(GUIDANCE)
        if isinstance(proposal, GenerationFailure):
            self._audit(scope, update, "interpret", proposal.value, key)
            return TaskReply(UNAVAILABLE)
        if self._arguments_protected(proposal.arguments):
            self._audit(scope, update, "interpret", "invalid_arguments", key)
            return TaskReply(GUIDANCE)
        try:
            result = await self._tools.propose(
                scope, proposal.name, proposal.arguments, text
            )
            if isinstance(result, Prepared):
                if self._arguments_protected(result.intent.arguments) or any(
                    value is not None and self._protected(value)
                    for value in (result.target_name, result.review_note)
                ):
                    self._audit(scope, update, "prepare", "protected_content", key)
                    return TaskReply(UNAVAILABLE)
                if await self._store.has_receipt(key):
                    self._audit(scope, update, "prepare", "already_processed", key)
                    return TaskReply(
                        "This request was already processed. List tasks to check the saved state."
                    )
                preview = self._confirmation.issue(origin, result)
                self._audit(
                    scope,
                    update,
                    result.intent.operation,
                    "preview" if preview else "invalid_preview",
                    key,
                )
                return TaskReply(
                    preview
                    or "Request a fresh preview with a shorter, complete instruction."
                )
            self._audit(scope, update, "list_tasks", "read", key)
            assert isinstance(result, tuple)
            tasks = tuple(
                sorted(
                    result,
                    key=lambda task: (
                        task.definition.email is not None,
                        task.definition.name.casefold(),
                        task.id,
                    ),
                )
            )
            return self._reply(*_render_listing(tasks))
        except ToolRejected as error:
            self._audit(scope, update, "interpret", error.error.value, key)
            answers = {
                ToolError.MISSING: "No reminder matched that name or ID.",
                ToolError.ACCOUNT: ACCOUNT_GUIDANCE,
                ToolError.SCHEDULE: SCHEDULE_GUIDANCE,
            }
            if error.error == ToolError.INVALID and proposal.name in (
                "create_task",
                "create_email_monitor",
            ):
                return TaskReply(
                    "The task details could not be validated. " + SCHEDULE_GUIDANCE
                )
            return TaskReply(answers.get(error.error, GUIDANCE))
        except StoreUnavailable:
            self._audit(scope, update, "interpret", "unavailable", key)
            return TaskReply(UNAVAILABLE)

    async def confirm(
        self, scope: Scope, reply: PreviewReply | None, update: int | str
    ) -> TaskReply:
        if not self._allowed(scope, "confirm"):
            self._audit(scope, update, "confirm", "denied")
            return TaskReply(BAD_CONFIRMATION)
        approval = (
            self._confirmation.verify(scope, reply) if reply is not None else None
        )
        if approval is None:
            self._audit(scope, update, "confirm", "invalid_confirmation")
            return TaskReply(BAD_CONFIRMATION)
        key = approval.delivery_key
        self._audit(scope, update, "confirm", "accepted", key)
        try:
            result = await self._tools.execute(scope, approval)
        except ToolRejected as error:
            self._audit(scope, update, "execute", error.error.value, key)
            return TaskReply(BAD_CONFIRMATION)
        assert isinstance(result, Outcome)
        self._audit(scope, update, approval.intent.operation, result.kind.value, key)
        return self._reply(_render(result))
