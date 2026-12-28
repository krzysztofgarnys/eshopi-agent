"""Validated, immutable values for an approved one-time submission."""

import re
import unicodedata
from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator, model_validator

from eshopi_agent.shared.email_message import ReplyThread


class EmailState(StrEnum):
    QUEUED = "queued"
    CLAIMED = "claimed"
    PERMITTED = "permitted"
    ACCEPTED = "accepted"
    FAILED = "failed"
    EXPIRED = "expired"
    REVOKED = "revoked"
    UNCERTAIN = "uncertain"


LABELS = {
    EmailState.QUEUED: "Queued",
    EmailState.CLAIMED: "In progress",
    EmailState.PERMITTED: "In progress",
    EmailState.ACCEPTED: "Accepted by SMTP server",
    EmailState.FAILED: "Failed",
    EmailState.EXPIRED: "Expired",
    EmailState.REVOKED: "Authorization changed",
    EmailState.UNCERTAIN: "Uncertain — review required",
}

CONNECTION_FAILURES = frozenset(
    {"connection_failed", "tls_failed", "authentication_failed"}
)

SAFE_REASONS = {
    "connection_failed": "The SMTP connection failed.",
    "tls_failed": "The configured SMTP TLS check failed.",
    "authentication_failed": "SMTP authentication failed.",
    "envelope_rejected": "The server rejected the approved envelope.",
    "smtp_rejected": "The server rejected the message.",
    "transport_interrupted": "The worker could not finish the SMTP connection.",
    "acknowledgement_unverified": "The server's acceptance could not be verified.",
    "authorization_changed": "The approved sender or worker authorization changed.",
    "expired": "The approval expired before submission.",
}


def mailbox(value: str) -> str:
    local, separator, domain = value.rpartition("@")
    atom = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
    label = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    if (
        not separator
        or not 1 <= len(local) <= 64
        or len(value) > 254
        or not re.fullmatch(rf"{atom}(?:\.{atom})*", local)
        or not re.fullmatch(rf"{label}(?:\.{label})+", domain)
    ):
        raise ValueError("Invalid mailbox")
    return value


def safe_content(value: str, *, multiline: bool = False) -> bool:
    return all(
        (multiline and char in "\n\r\t")
        or not unicodedata.category(char).startswith("C")
        for char in value
    ) and (not multiline or "\r" not in value.replace("\r\n", ""))


class SenderIdentity(BaseModel, strict=True, extra="forbid", frozen=True):
    account_id: UUID
    alias: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")
    from_address: str
    authorization_generation: int = Field(gt=0)
    profile_revision: int = Field(gt=0)
    credential_revision: int = Field(gt=0)

    _address = field_validator("from_address")(mailbox)


class MessageContent(
    BaseModel, strict=True, extra="forbid", frozen=True, hide_input_in_errors=True
):
    recipients: tuple[str, ...] = Field(min_length=1, max_length=5, repr=False)
    subject: str = Field(min_length=1, max_length=512, repr=False)
    body: str = Field(min_length=1, max_length=4096, repr=False)
    thread: ReplyThread | None = Field(default=None, repr=False)

    @model_validator(mode="after")
    def validate_content(self) -> "MessageContent":
        for recipient in self.recipients:
            mailbox(recipient)
        if (
            len({recipient.casefold() for recipient in self.recipients})
            != len(self.recipients)
            or not self.subject.strip()
            or not safe_content(self.subject)
            or not self.body.strip()
            or not safe_content(self.body, multiline=True)
        ):
            raise ValueError("Invalid message content")
        return self


class ApprovedEmail(
    BaseModel, strict=True, extra="forbid", frozen=True, hide_input_in_errors=True
):
    sender: SenderIdentity
    content: MessageContent
    reply_draft_id: UUID | None = None
    reply_revision: int | None = Field(default=None, gt=0)
    reply_grant_id: UUID | None = None
    reply_locale: Literal["en", "pl"] | None = None

    @model_validator(mode="after")
    def validate_reply(self) -> "ApprovedEmail":
        if self.reply_locale is not None and self.reply_draft_id is None:
            raise ValueError("Invalid reply locale")
        fields = (
            self.reply_draft_id,
            self.reply_revision,
            self.reply_grant_id,
            self.content.thread,
        )
        if any(value is not None for value in fields) and (
            not all(value is not None for value in fields)
            or len(self.content.recipients) != 1
        ):
            raise ValueError("Invalid reply binding")
        return self


class EmailStatus(BaseModel, strict=True, frozen=True):
    id: UUID
    state: EmailState
    safe_reason: str | None
    created_at: datetime
    updated_at: datetime
    settled_at: datetime | None
