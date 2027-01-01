"""Authenticate complete, short-lived previews without a pending-proposal store."""

import hmac
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from secrets import token_bytes
from time import time
from typing import Annotated

from pydantic import BaseModel, Field, JsonValue

from eshopi_agent.bot.smtp_email_tools import SEND
from eshopi_agent.bot.tools import Approval, Intent, Prepared, Scope
from eshopi_agent.shared.outbound_email import ApprovedEmail
from eshopi_agent.workflows.manual import RUN_WORKFLOW
from eshopi_agent.workflows.schedule import PAUSE_WORKFLOW, SCHEDULE_WORKFLOW

PREVIEW_MARKER = "eshopi-confirm-v1:"
WORKFLOW_HEADER = "Proposed workflow start for one run. Reply directly with /confirm within five minutes."
WORKFLOW_SCHEDULE_HEADER = "Proposed workflow schedule change. Reply directly with /confirm within five minutes."
WORKFLOW_OPERATIONS = frozenset({RUN_WORKFLOW, SCHEDULE_WORKFLOW, PAUSE_WORKFLOW})
PREVIEW_HEADER = (
    "Proposed change. Reply directly with /confirm within five minutes of your request."
)
PREVIEW_HEADER_PL = "Proponowana zmiana. Odpowiedz bezpośrednio poleceniem /confirm w ciągu pięciu minut."
RECURRING_DELIVERY = "Authorize recurring Telegram reminders to the private chat shown."
EMAIL_DELIVERY = "Authorize recurring read-only INBOX access and count-only alerts to the private chat shown."
DELIVERY_OPERATIONS = frozenset({"create_task", "resume_task"})
TTL_SECONDS = 300
MAX_PREVIEW_LENGTH = 2000
OUTBOUND_HEADER = (
    "Proposed email. Reply directly with /confirm within five minutes of your request."
)
OUTBOUND_HEADER_PL = "Proponowany e-mail. Odpowiedz bezpośrednio poleceniem /confirm w ciągu pięciu minut."
OUTBOUND_META = "\nApproval details\n"
SEND_REPLY = "send_email_reply"
CONTEXT_DISCARD = "discard_contextual_email_reply"
RECORD_CAPABILITY_GAP = "record_capability_gap"
GAP_HEADER = (
    "Record this capability gap only if it matches your request. "
    "Reply directly with /confirm within five minutes. This records demand only."
)
GAP_HEADER_PL = (
    "Zapisz ten brak funkcji tylko wtedy, gdy odpowiada Twojej prośbie. "
    "Odpowiedz bezpośrednio poleceniem /confirm w ciągu pięciu minut. "
    "To zapisze tylko zapotrzebowanie."
)
type TrustedID = Annotated[int, Field(gt=0, le=2**63 - 1)]


@dataclass(frozen=True)
class Origin:
    scope: Scope
    delivery_key: str = field(repr=False)
    received_at: int


@dataclass(frozen=True)
class PreviewReply:
    text: str = field(repr=False)
    bot: int
    chat: int


class PreviewBody(BaseModel, strict=True, extra="forbid"):
    operation: str
    arguments: dict[str, JsonValue]
    target_name: str | None
    review_note: str | None
    recurring_delivery: str | None
    actor: TrustedID
    chat: TrustedID
    bot: TrustedID
    original_request: str
    expires_at: int


def _delivery_text(operation: str, arguments: dict[str, JsonValue]) -> str | None:
    if operation == "create_email_monitor" or (
        operation == "resume_task" and arguments.get("email") is not None
    ):
        return EMAIL_DELIVERY
    return RECURRING_DELIVERY if operation in DELIVERY_OPERATIONS else None


def _render_outbound(body: PreviewBody) -> str:
    approved = ApprovedEmail.model_validate_json(json.dumps(body.arguments))
    sender, message = approved.sender, approved.content
    header, from_label, to_label, subject_label, body_label = (
        (OUTBOUND_HEADER_PL, "Od", "Do", "Temat", "Treść")
        if approved.reply_locale == "pl"
        else (OUTBOUND_HEADER, "From", "To", "Subject", "Body")
    )
    envelope = (
        f"{header}\n{from_label}: {sender.alias} <{sender.from_address}>"
        f"\n{to_label}: {', '.join(message.recipients)}"
        f"\n{subject_label}: {message.subject}\n{body_label}:\n"
    )
    metadata = body.model_dump()
    del metadata["arguments"]["content"]["body"]
    return f"{envelope}{message.body}{OUTBOUND_META}{json.dumps(metadata, ensure_ascii=False, separators=(',', ':'))}"


def _plain_header(body: PreviewBody) -> str:
    if body.operation == RUN_WORKFLOW:
        return WORKFLOW_HEADER
    if body.operation in {SCHEDULE_WORKFLOW, PAUSE_WORKFLOW}:
        return WORKFLOW_SCHEDULE_HEADER
    if body.operation == RECORD_CAPABILITY_GAP:
        return GAP_HEADER_PL if body.arguments.get("locale") == "pl" else GAP_HEADER
    if body.operation == CONTEXT_DISCARD and body.arguments.get("locale") == "pl":
        return PREVIEW_HEADER_PL
    return PREVIEW_HEADER


class Confirmation:
    def __init__(self, clock: Callable[[], float] = time) -> None:
        self._clock = clock
        self._key = token_bytes(32)
        self._consumed: dict[str, int] = {}

    def _tag(self, text: str) -> str:
        return hmac.digest(self._key, text.encode(), "sha256").hex()

    def issue(self, origin: Origin, prepared: Prepared) -> str | None:
        now = self._clock()
        expiry = origin.received_at + TTL_SECONDS
        if not origin.received_at <= now < expiry:
            return None
        try:
            arguments = json.loads(prepared.intent.arguments)
            body = PreviewBody(
                operation=prepared.intent.operation,
                arguments=arguments,
                target_name=prepared.target_name,
                review_note=prepared.review_note,
                recurring_delivery=_delivery_text(prepared.intent.operation, arguments),
                actor=origin.scope.actor,
                chat=origin.scope.chat,
                bot=origin.scope.bot,
                original_request=origin.delivery_key,
                expires_at=expiry,
            )
            if body.operation in {SEND, SEND_REPLY}:
                signed = _render_outbound(body)
            else:
                indent = None if body.operation in WORKFLOW_OPERATIONS else 2
                signed = f"{_plain_header(body)}\n{body.model_dump_json(indent=indent, ensure_ascii=False)}"
            preview = f"{signed}\n{PREVIEW_MARKER}{self._tag(signed)}"
            if len(preview.encode("utf-16-le")) // 2 <= MAX_PREVIEW_LENGTH:
                return preview
        except (AttributeError, ValueError, UnicodeError):
            return None
        return None

    def authenticate_workflow(
        self, scope: Scope, reply: PreviewReply
    ) -> Approval | None:
        authenticated = self._authenticate(scope, reply)
        if (
            authenticated is None
            or authenticated[0].intent.operation not in WORKFLOW_OPERATIONS
        ):
            return None
        return authenticated[0]

    def verify(self, scope: Scope, reply: PreviewReply) -> Approval | None:
        authenticated = self._authenticate(scope, reply)
        if authenticated is None:
            return None
        approval, expires_at, now = authenticated
        if approval.intent.operation in WORKFLOW_OPERATIONS:
            return None
        key = approval.delivery_key
        if key in self._consumed:
            return None
        self._consumed = {
            previous: expiry
            for previous, expiry in self._consumed.items()
            if expiry > now
        }
        self._consumed[key] = expires_at
        return approval

    def _authenticate(
        self, scope: Scope, reply: PreviewReply
    ) -> tuple[Approval, int, float] | None:
        if reply.bot != scope.bot or reply.chat != scope.chat:
            return None
        signed, separator, tag = reply.text.rpartition(f"\n{PREVIEW_MARKER}")
        if not separator or len(reply.text) > MAX_PREVIEW_LENGTH or len(tag) != 64:
            return None
        try:
            if not hmac.compare_digest(self._tag(signed), tag):
                return None
            header, _, plain = signed.partition("\n")
            if header in {
                PREVIEW_HEADER,
                PREVIEW_HEADER_PL,
                GAP_HEADER,
                GAP_HEADER_PL,
                WORKFLOW_HEADER,
                WORKFLOW_SCHEDULE_HEADER,
            }:
                body = PreviewBody.model_validate_json(plain)
                if body.operation in {SEND, SEND_REPLY} or header != _plain_header(
                    body
                ):
                    return None
            elif header in {OUTBOUND_HEADER, OUTBOUND_HEADER_PL}:
                display, marker, metadata = signed.rpartition(OUTBOUND_META)
                if not marker:
                    return None
                _, delimiter, message = display.partition(
                    "\nTreść:\n" if header == OUTBOUND_HEADER_PL else "\nBody:\n"
                )
                if not delimiter:
                    return None
                data = json.loads(metadata)
                data["arguments"]["content"]["body"] = message
                body = PreviewBody.model_validate(data)
                if (
                    body.operation not in {SEND, SEND_REPLY}
                    or _render_outbound(body) != signed
                ):
                    return None
            else:
                return None
        except (ValueError, KeyError, TypeError, UnicodeError):
            return None
        now = self._clock()
        expected = Scope(body.actor, body.chat, body.bot)
        key = body.original_request
        expected_delivery = _delivery_text(body.operation, body.arguments)
        if (
            scope != expected
            or body.recurring_delivery != expected_delivery
            or not body.expires_at - TTL_SECONDS <= now < body.expires_at
        ):
            return None
        return (
            Approval(
                expected,
                Intent(
                    body.operation,
                    json.dumps(
                        body.arguments, ensure_ascii=False, separators=(",", ":")
                    ),
                ),
                key,
            ),
            body.expires_at,
            now,
        )
