"""Convert literal Telegram input to a reviewable email proposal."""

import re
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel

from eshopi_agent.bot.tools import (
    Intent,
    Prepared,
    Scope,
    Tool,
    ToolError,
    ToolRejected,
)
from eshopi_agent.persistence.email.outbound_queue import QueueResult, StatusResult
from eshopi_agent.shared.outbound_email import (
    ApprovedEmail,
    MessageContent,
    SenderIdentity,
)

SEND = "send_email"
STATUS = "email_delivery_status"
BODY_MARKER = re.compile(r"(?m)^Body:\r?\n")
STATUS_REQUEST = re.compile(
    r"Check email delivery status for ([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})[.?]?",
    re.IGNORECASE,
)
PREAMBLE = re.compile(
    r"Send (?:an )?email from (?P<alias>[a-z0-9][a-z0-9_-]{0,31}) to "
    r'(?P<recipients>[^\r\n]+?) with subject "(?P<subject>[^"\r\n]+)"\.?',
    re.IGNORECASE | re.ASCII,
)

GUIDANCE = (
    'Use Send an email from <alias> to <address> with subject "<subject>". '
    "For multiple recipients, separate addresses with commas. "
    "Start the next line with Body: and put the exact message on the following line."
)


class OutboundQueue(Protocol):
    async def sender(self, alias: str) -> SenderIdentity | None: ...
    async def enqueue(
        self, scope: Scope, key: str, email: ApprovedEmail
    ) -> QueueResult: ...
    async def status(self, scope: Scope, job_id: UUID) -> StatusResult: ...


class SendArgs(BaseModel, strict=True, extra="forbid"):
    alias: str
    recipients: tuple[str, ...]
    subject: str


class StatusArgs(BaseModel, strict=True, extra="forbid"):
    job_id: UUID


def split_body(source: str) -> tuple[str, str | None]:
    delimiter = BODY_MARKER.search(source)
    if delimiter is None:
        return source, None
    return source[: delimiter.start()].removesuffix("\n").removesuffix("\r"), source[
        delimiter.end() :
    ]


def parse_send(source: str) -> tuple[str, MessageContent]:
    preamble, body = split_body(source)
    match = PREAMBLE.fullmatch(preamble)
    if match is None or body is None:
        raise ValueError("Invalid send request")
    return match["alias"], MessageContent(
        recipients=tuple(
            address.strip(" ") for address in match["recipients"].split(",")
        ),
        subject=match["subject"],
        body=body,
    )


def status_reference(source: str) -> UUID | None:
    match = STATUS_REQUEST.fullmatch(source.strip())
    return UUID(match[1]) if match is not None else None


def smtp_tools(store: OutboundQueue) -> tuple[Tool[QueueResult], Tool[StatusResult]]:
    async def prepare(scope: Scope, args: BaseModel, source: str) -> Prepared:
        assert isinstance(args, SendArgs)
        try:
            alias, content = parse_send(source)
        except ValueError:
            raise ToolRejected(ToolError.INVALID) from None
        if (alias, content.recipients, content.subject) != (
            args.alias,
            args.recipients,
            args.subject,
        ):
            raise ToolRejected(ToolError.INVALID)
        sender = await store.sender(alias.lower())
        if sender is None:
            raise ToolRejected(ToolError.ACCOUNT)
        email = ApprovedEmail(sender=sender, content=content)
        return Prepared(Intent(SEND, email.model_dump_json()))

    async def enqueue(scope: Scope, args: BaseModel, key: str) -> QueueResult:
        assert isinstance(args, ApprovedEmail)
        return await store.enqueue(scope, key, args)

    async def status(scope: Scope, args: BaseModel, key: str) -> StatusResult:
        assert isinstance(args, StatusArgs)
        return await store.status(scope, args.job_id)

    def verify_reference(args: BaseModel, source: str) -> None:
        assert isinstance(args, StatusArgs)
        if args.job_id != status_reference(source):
            raise ToolRejected(ToolError.INVALID)

    return (
        Tool(
            SEND,
            "Propose one email from the supplied send preamble. Copy the exact alias, "
            "ordered recipient addresses and literal subject. The application extracts the body.",
            SendArgs,
            enqueue,
            ApprovedEmail,
            prepare,
        ),
        Tool(
            STATUS,
            "Check one email delivery status by its exact supplied UUID.",
            StatusArgs,
            status,
            check_source=verify_reference,
        ),
    )
