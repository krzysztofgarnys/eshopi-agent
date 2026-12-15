"""Authenticate complete, short-lived previews without a pending-proposal store."""

import hmac
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from secrets import token_bytes
from time import time
from typing import Annotated

from pydantic import BaseModel, Field, JsonValue, ValidationError

from eshopi_agent.bot.tools import Approval, Intent, Prepared, Scope

PREVIEW_MARKER = "eshopi-confirm-v1:"
PREVIEW_HEADER = (
    "Proposed change. Reply directly with /confirm within five minutes of your request."
)
RECURRING_DELIVERY = "Authorize recurring Telegram reminders to the private chat shown."
EMAIL_DELIVERY = "Authorize recurring read-only INBOX access and count-only alerts to the private chat shown."
DELIVERY_OPERATIONS = frozenset({"create_task", "resume_task"})
TTL_SECONDS = 300
MAX_PREVIEW_LENGTH = 2000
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
            signed = f"{PREVIEW_HEADER}\n{body.model_dump_json(indent=2, ensure_ascii=False)}"
            preview = f"{signed}\n{PREVIEW_MARKER}{self._tag(signed)}"
            if len(preview.encode("utf-16-le")) // 2 <= MAX_PREVIEW_LENGTH:
                return preview
        except (AttributeError, ValueError, UnicodeError):
            return None
        return None

    def verify(self, scope: Scope, reply: PreviewReply) -> Approval | None:
        if reply.bot != scope.bot or reply.chat != scope.chat:
            return None
        signed, separator, tag = reply.text.rpartition(f"\n{PREVIEW_MARKER}")
        if not separator or len(reply.text) > MAX_PREVIEW_LENGTH or len(tag) != 64:
            return None
        try:
            if not hmac.compare_digest(self._tag(signed), tag):
                return None
            if not signed.startswith(f"{PREVIEW_HEADER}\n"):
                return None
            body = PreviewBody.model_validate_json(
                signed.removeprefix(f"{PREVIEW_HEADER}\n")
            )
        except (ValidationError, TypeError, UnicodeError):
            return None
        now = self._clock()
        expected = Scope(body.actor, body.chat, body.bot)
        key = body.original_request
        expected_delivery = _delivery_text(body.operation, body.arguments)
        if (
            scope != expected
            or body.recurring_delivery != expected_delivery
            or not body.expires_at - TTL_SECONDS <= now < body.expires_at
            or key in self._consumed
        ):
            return None
        self._consumed = {
            previous: expiry
            for previous, expiry in self._consumed.items()
            if expiry > now
        }
        self._consumed[key] = body.expires_at
        return Approval(
            expected,
            Intent(
                body.operation,
                json.dumps(body.arguments, ensure_ascii=False, separators=(",", ":")),
            ),
            key,
        )
