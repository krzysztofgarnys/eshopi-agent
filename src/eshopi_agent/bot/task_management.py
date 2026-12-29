"""Read-only interpretation and explicit confirmation of Telegram task changes."""

import json
import logging
import re
from asyncio import timeout
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import groupby
from time import time
from uuid import UUID

from eshopi_agent.bot.capabilities import (
    INTENT_DEFINITION,
    INTERPRET,
    Capability,
    CapabilityIntent,
    GapConfirmationArgs,
    capability_rows,
    configuration_blocker,
    gap_rows,
    semantic_instructions,
    validate_gap_id,
)
from eshopi_agent.bot.conversation import MAX_TEXT_LENGTH, TOO_LONG
from eshopi_agent.bot.conversational_email_replies import COMMANDS as CONTEXT_COMMANDS
from eshopi_agent.bot.email_reply_commands import COMMAND as REPLY_COMMAND
from eshopi_agent.bot.email_reply_commands import COMMANDS as REPLY_COMMANDS
from eshopi_agent.bot.email_reply_commands import OPERATIONS as REPLY_OPERATIONS
from eshopi_agent.bot.email_reply_commands import ReplyCommands
from eshopi_agent.bot.smtp_email_tools import GUIDANCE as SMTP_GUIDANCE
from eshopi_agent.bot.smtp_email_tools import (
    SEND,
    STATUS,
    OutboundQueue,
    StatusArgs,
    parse_send,
    split_body,
    status_reference,
)
from eshopi_agent.bot.task_confirmation import (
    PREVIEW_MARKER,
    RECORD_CAPABILITY_GAP,
    TTL_SECONDS,
    Confirmation,
    Origin,
    PreviewReply,
)
from eshopi_agent.bot.task_tools import (
    INTERVAL_INSTRUCTIONS,
    AmbiguousTaskChange,
    SelectArgs,
    registry,
)
from eshopi_agent.bot.tools import (
    Approval,
    Intent,
    Prepared,
    Scope,
    ToolError,
    ToolRejected,
    validate_arguments,
)
from eshopi_agent.persistence.conversation.capability_gaps import PostgresCapabilityGaps
from eshopi_agent.persistence.email.outbound_queue import QueueResult, StatusResult
from eshopi_agent.shared.outbound_email import LABELS, SAFE_REASONS
from eshopi_agent.shared.tasks import (
    Change,
    EmailAccountListing,
    Outcome,
    OutcomeKind,
    StoreUnavailable,
    Task,
    TaskStore,
)
from eshopi_agent.shared.text_generation import (
    FunctionProposal,
    FunctionProposer,
    GenerationFailure,
    GenerationRequest,
    TextMessage,
)

LOG = logging.getLogger("eshopi_agent.task_management")
INSTRUCTIONS = (
    "Interpret one private request to manage reminders or email monitors. Never propose a mutation for questions,"
    " negations, quoted examples, ambiguous requests, or multiple intents. Only use the declared"
    " functions. Preserve user-supplied reminder text and names. Do not invent missing fields,"
    " time zones or targets. Use null for missing or inapplicable arguments."
    " For a clear pause, resume, or delete request, use the exact supplied name; the application checks for duplicate names."
    " Use only a user-supplied provisioned email account alias. Never request credentials."
    " Use list_email_accounts for account inventory requests in English or Polish."
    " For unsupported schedules return no function call. " + INTERVAL_INSTRUCTIONS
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
NO_SELECTION = "No active task selection. Send the original task request again."


@dataclass(frozen=True)
class TaskReply:
    text: str = field(repr=False)
    followups: tuple[str, ...] = field(default=(), repr=False)


@dataclass(frozen=True)
class TaskSelection:
    origin: Origin
    change: Change
    task_ids: tuple[UUID, ...]

    @property
    def expires_at(self) -> int:
        return self.origin.received_at + TTL_SECONDS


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
            "classification_configuration": (
                "AI classification is paused. Check the classifier configuration. "
                "Email counts continue while the monitor is authorized."
            ),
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


def _render_email_accounts(listing: EmailAccountListing) -> tuple[str, ...]:
    if not listing.accounts:
        return ("No email accounts are registered.",)
    messages: list[str] = []
    current = "Email accounts"
    for account in listing.accounts:
        status = "enabled" if account.enabled else "disabled"
        heading = f"{account.alias} · {account.host}:{account.port} · {status}"
        entries = []
        for monitor in account.monitors:
            mode = "on" if monitor.classification else "off (count-only)"
            delivery = (
                "Reauthorization required"
                if monitor.reauthorization_required
                else monitor.delivery.value
            )
            entries.append(
                f"Monitor: {monitor.name} · {monitor.schedule.label()} · {monitor.state.value}\n"
                f"AI classification: {mode} · Delivery: {delivery}"
            )
        prefix = f"\n\n{heading}"
        for entry in entries or ["No monitoring tasks."]:
            candidate = f"{current}{prefix}\n{entry}"
            if _wire_length(candidate) > LIST_MESSAGE_LIMIT:
                messages.append(current)
                current = f"Email accounts\n\n{heading}\n{entry}"
            else:
                current = candidate
            prefix = ""
    messages.append(current)
    return tuple(messages)


class TaskManagement:
    def __init__(
        self,
        authorized_user: int,
        bot_id: int,
        proposer: FunctionProposer | None,
        store: TaskStore,
        secrets: tuple[str, ...],
        clock: Callable[[], float] | None = None,
        classification_enabled: bool = False,
        outbound: OutboundQueue | None = None,
        replies: ReplyCommands | None = None,
        gaps: PostgresCapabilityGaps | None = None,
        conversational_replies_enabled: bool = False,
    ) -> None:
        self._authorized_user = authorized_user
        self._bot_id = bot_id
        self._proposer = proposer
        self._store = store
        self._tools = registry(store, self._allowed, classification_enabled, outbound)
        self.capabilities = (
            *self._tools.capabilities,
            Capability(
                "email_reply",
                "Email discovery and reply drafting",
                REPLY_COMMANDS,
                replies is not None,
                True,
            ),
            Capability(
                "conversational_email_reply",
                "Conversational replies and draft feedback",
                tuple(dict.fromkeys(action for action, _, _ in CONTEXT_COMMANDS)),
                conversational_replies_enabled,
                True,
            ),
        )
        self._gaps = gaps
        self._outbound = outbound
        self._replies = replies
        self._secrets = tuple(secret for secret in secrets if secret)
        self._clock = time if clock is None else clock
        self._confirmation = Confirmation(self._clock)
        self._selections: dict[Scope, TaskSelection] = {}

    @property
    def confirmation(self) -> Confirmation:
        return self._confirmation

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

    def _offer_selection(
        self, origin: Origin, ambiguity: AmbiguousTaskChange
    ) -> TaskReply:
        selection = TaskSelection(
            origin, ambiguity.change, tuple(task.id for task in ambiguity.tasks)
        )
        if not origin.received_at <= self._clock() < selection.expires_at:
            return TaskReply(NO_SELECTION)
        heading = (
            f"Which task do you want to {selection.change.name.lower()}? "
            "Send its number as your next message within five minutes."
        )
        messages: list[str] = []
        current = heading
        for number, task in enumerate(ambiguity.tasks, start=1):
            entry = (
                f"{number}. {task.definition.name} · {task.definition.schedule.label()} · "
                f"{task.state.value} · delivery {task.delivery.value} · ID {task.id}"
            )
            if _wire_length(f"{current}\n{entry}") > LIST_MESSAGE_LIMIT:
                messages.append(current)
                current = heading
            current += f"\n{entry}"
        reply = self._reply(*messages, current)
        if reply.text != UNAVAILABLE:
            self._selections[origin.scope] = selection
        return reply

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

    def _email_status(self, result: StatusResult) -> TaskReply:
        status = result.status
        if status is None:
            return self._reply("No email delivery matched that reference.")
        text = f"Email {status.id}\n{LABELS[status.state]}"
        text += f"\nQueued at {status.created_at.isoformat()}"
        text += f"\nUpdated at {status.updated_at.isoformat()}"
        if status.settled_at is not None:
            text += f"\nSettled at {status.settled_at.isoformat()}"
        reason = SAFE_REASONS.get(status.safe_reason or "")
        if reason:
            text += f"\n{reason}"
        return self._reply(text)

    async def capability_report(self, scope: Scope, command: str) -> TaskReply:
        if not self._allowed(scope, command):
            return TaskReply(UNAVAILABLE)
        if command == "/skills":
            heading, rows = (
                "Implemented capabilities",
                capability_rows(self.capabilities),
            )
            if self._proposer is None:
                rows = (
                    "Natural-language task interpretation is disabled or not configured.",
                    *rows,
                )
        elif command == "/gaps":
            counts = await self._gaps.counts(scope) if self._gaps is not None else None
            if counts is None:
                return TaskReply("Capability gaps are unavailable right now.")
            if not counts:
                return TaskReply("No capability gaps have been recorded.")
            heading, rows = "Recorded capability gaps", gap_rows(counts)
        else:
            return TaskReply(UNAVAILABLE)
        messages: list[str] = []
        current = heading
        for row in rows:
            if _wire_length(f"{current}\n{row}") > LIST_MESSAGE_LIMIT:
                messages.append(current)
                current = heading
            current += f"\n{row}"
        return self._reply(*messages, current)

    async def _interpret_capability(
        self, origin: Origin, update: int | str, arguments: str
    ) -> TaskReply:
        def clarify(reason: str) -> TaskReply:
            self._audit(
                origin.scope, update, "capability_intent", reason, origin.delivery_key
            )
            return TaskReply(GUIDANCE)

        try:
            intent = validate_arguments(CapabilityIntent, arguments)
        except ToolRejected:
            return clarify("invalid_arguments")
        if intent.disposition == "ambiguous":
            if intent.capability_id is not None or intent.request_kind is not None:
                return clarify("invalid_arguments")
            return clarify("ambiguous")
        if intent.disposition == "implemented":
            if intent.capability_id is None or intent.request_kind is not None:
                return clarify("invalid_arguments")
            for item in self.capabilities:
                if item.identifier == intent.capability_id:
                    if not item.configured:
                        return self._reply(
                            f"{item.label} is unavailable with the current configuration."
                        )
                    return self._reply(
                        f"{item.label} is implemented. Use the existing workflow: {item.workflow_references[0]}."
                    )
            return clarify("unknown_implemented_reference")
        if intent.capability_id is None or intent.request_kind != "direct_affirmative":
            return clarify("invalid_arguments")
        gap = validate_gap_id(intent.capability_id, self.capabilities)
        if isinstance(gap, str):
            return clarify(gap)
        if not self._allowed(origin.scope, "interpret") or not self._valid_origin(
            origin
        ):
            self._audit(
                origin.scope, update, "capability_intent", "denied", origin.delivery_key
            )
            return TaskReply(UNAVAILABLE)
        if not origin.received_at <= self._clock() < origin.received_at + TTL_SECONDS:
            self._audit(
                origin.scope,
                update,
                "capability_intent",
                "stale_origin",
                origin.delivery_key,
            )
            return TaskReply("Send a fresh request to propose this capability gap.")
        capability_id, label = gap
        candidate = GapConfirmationArgs(
            capability_id=capability_id, locale=intent.locale
        )
        prepared = Prepared(
            Intent(RECORD_CAPABILITY_GAP, candidate.model_dump_json()),
            target_name=label,
        )
        preview = self._confirmation.issue(origin, prepared)
        if preview is None:
            self._audit(
                origin.scope,
                update,
                "capability_intent",
                "stale_origin",
                origin.delivery_key,
            )
            return TaskReply("Send a fresh request to propose this capability gap.")
        self._audit(
            origin.scope, update, "capability_intent", "preview", origin.delivery_key
        )
        return TaskReply(preview)

    async def _confirm_capability_gap(
        self, approval: Approval, update: int | str
    ) -> TaskReply:
        scope, key = approval.scope, approval.delivery_key
        try:
            candidate = validate_arguments(
                GapConfirmationArgs, approval.intent.arguments
            )
        except ToolRejected:
            self._audit(scope, update, "capability_gap", "invalid_arguments", key)
            return TaskReply(BAD_CONFIRMATION)
        gap = validate_gap_id(candidate.capability_id, self.capabilities)
        if isinstance(gap, str):
            self._audit(scope, update, "capability_gap", gap, key)
            return TaskReply(BAD_CONFIRMATION)
        capability_id, label = gap
        outcome = (
            await self._gaps.record(scope, key, capability_id, label)
            if self._gaps
            else "unverified"
        )
        self._audit(scope, update, "capability_gap", outcome, key)
        notice = {
            "saved": "Recorded this capability gap.",
            "duplicate": "An observation was already recorded for this request.",
            "pending": "Submitted this capability for human review.",
            "rejected": "This category was previously declined during review.",
            "unverified": "Could not verify recording this capability gap.",
        }[outcome]
        return self._reply(f"{label} is unavailable. {notice}")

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
        if REPLY_COMMAND.match(text):
            if self._replies is None:
                return TaskReply("AI email replies are disabled.")
            response = await self._replies.propose(origin, text, self._confirmation)
            if any(secret in response for secret in self._secrets):
                return TaskReply(UNAVAILABLE)
            return TaskReply(response)
        now = self._clock()
        self._selections = {
            scope: selection
            for scope, selection in self._selections.items()
            if selection.expires_at > now
        }
        selection = self._selections.get(scope)
        if selection is not None:
            original_message = int(selection.origin.delivery_key.rsplit(":", 1)[-1])
            if int(key.rsplit(":", 1)[-1]) <= original_message:
                return TaskReply(NO_SELECTION)
            self._selections.pop(scope)
        preamble, body = split_body(text) if self._outbound else (text, None)
        if body is not None:
            try:
                parse_send(text)
            except ValueError:
                return TaskReply(SMTP_GUIDANCE)
        elif self._outbound and re.match(
            r"(?i)^\s*(?:please\s+)?send\s+(?:an\s+)?email\b", text
        ):
            return TaskReply(SMTP_GUIDANCE)
        semantic_eligible = (
            selection is None and body is None and not text.strip().isdecimal()
        )
        reference = status_reference(text) if self._outbound else None
        if reference is not None:
            proposal: FunctionProposal | GenerationFailure | None = FunctionProposal(
                STATUS, StatusArgs(job_id=reference).model_dump_json()
            )
        elif re.fullmatch(r"[0-9]+", text.strip()):
            if (
                selection is None
                or not selection.origin.received_at <= origin.received_at <= now
            ):
                return TaskReply(NO_SELECTION)
            number = int(text)
            if not 1 <= number <= len(selection.task_ids):
                return TaskReply(
                    "That number is out of range. Send the original task request again."
                )
            # Reuse the normal owner-scoped UUID preparation, with no second model call.
            text = str(selection.task_ids[number - 1])
            key = selection.origin.delivery_key
            origin = Origin(scope, key, origin.received_at)
            proposal = FunctionProposal(
                selection.change.value, SelectArgs(selector=text).model_dump_json()
            )
        else:
            if semantic_eligible:
                blocker = configuration_blocker(text, self.capabilities)
                if blocker is not None:
                    return self._reply(blocker)
            if self._proposer is None:
                self._audit(scope, update, "interpret", "proposer_unavailable", key)
                return TaskReply(UNAVAILABLE)
            definitions = self._tools.definitions()
            instructions = INSTRUCTIONS
            if semantic_eligible:
                instructions += semantic_instructions(self.capabilities)
                definitions = (*definitions, INTENT_DEFINITION)
            if body is not None:
                instructions = "Interpret one email send preamble. Use only send_email and copy its literal fields."
            request = GenerationRequest(instructions, (TextMessage("user", preamble),))
            try:
                async with timeout(request.deadline_seconds):
                    proposal = await self._proposer.propose(request, definitions)
            except TimeoutError:
                proposal = GenerationFailure.TIMEOUT
        if proposal is None:
            self._audit(scope, update, "interpret", "clarification_needed", key)
            return TaskReply(SMTP_GUIDANCE if body is not None else GUIDANCE)
        if isinstance(proposal, GenerationFailure):
            self._audit(scope, update, "interpret", proposal.value, key)
            return TaskReply(UNAVAILABLE)
        if body is not None and proposal.name != SEND:
            return TaskReply(SMTP_GUIDANCE)
        if self._arguments_protected(proposal.arguments):
            operation = (
                "capability_intent" if proposal.name == INTERPRET else "interpret"
            )
            self._audit(scope, update, operation, "invalid_arguments", key)
            return TaskReply(GUIDANCE)
        if proposal.name == INTERPRET:
            if not semantic_eligible:
                return TaskReply(GUIDANCE)
            return await self._interpret_capability(origin, update, proposal.arguments)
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
                if result.intent.operation != SEND and await self._store.has_receipt(
                    key
                ):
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
            self._audit(scope, update, proposal.name, "read", key)
            if isinstance(result, StatusResult):
                return self._email_status(result)
            if isinstance(result, EmailAccountListing):
                return self._reply(*_render_email_accounts(result))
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
        except AmbiguousTaskChange as ambiguity:
            self._audit(
                scope, update, ambiguity.change.value, "selection_required", key
            )
            return self._offer_selection(origin, ambiguity)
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
            return TaskReply(
                answers.get(
                    error.error, SMTP_GUIDANCE if proposal.name == SEND else GUIDANCE
                )
            )
        except StoreUnavailable:
            self._audit(scope, update, "interpret", "unavailable", key)
            return TaskReply(UNAVAILABLE)

    async def confirm(
        self, scope: Scope, reply: PreviewReply | None, update: int | str
    ) -> TaskReply:
        if not self._allowed(scope, "confirm"):
            self._audit(scope, update, "confirm", "denied")
            return TaskReply(BAD_CONFIRMATION)
        self._selections.pop(scope, None)
        approval = (
            self._confirmation.verify(scope, reply) if reply is not None else None
        )
        if approval is None:
            self._audit(scope, update, "confirm", "invalid_confirmation")
            return TaskReply(BAD_CONFIRMATION)
        key = approval.delivery_key
        self._audit(scope, update, "confirm", "accepted", key)
        if approval.intent.operation == RECORD_CAPABILITY_GAP:
            return await self._confirm_capability_gap(approval, update)
        if approval.intent.operation in REPLY_OPERATIONS:
            if self._replies is None:
                return TaskReply(BAD_CONFIRMATION)
            return self._reply(await self._replies.confirm(approval))
        try:
            result = await self._tools.execute(scope, approval)
        except ToolRejected as error:
            self._audit(scope, update, "execute", error.error.value, key)
            return TaskReply(BAD_CONFIRMATION)
        if isinstance(result, QueueResult):
            self._audit(scope, update, SEND, result.outcome, key)
            if result.id is not None:
                return self._reply(f"Queued email {result.id}")
            if result.outcome == "unverified":
                return self._reply(
                    "Email queueing could not be verified. Review the saved operation before requesting another send."
                )
            return self._reply("Email could not be queued. Request a fresh preview.")
        assert isinstance(result, Outcome)
        self._audit(scope, update, approval.intent.operation, result.kind.value, key)
        return self._reply(_render(result))
