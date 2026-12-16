"""Scheduled email handler orchestration, with no bot or model dependency."""

import re
from collections.abc import Awaitable, Callable
from time import monotonic
from typing import Protocol

from eshopi_agent.worker.email_imap import (
    Endpoint,
    FailureKind,
    ImapFailure,
    MailboxSnapshot,
    ReadCursor,
    scan,
)
from eshopi_agent.worker.email_repository import EmailNotice, ReadPermit
from eshopi_agent.worker.execution import (
    Claim,
    DeliveryResult,
    Dispatch,
    Handler,
    Preparation,
    Reason,
    ReminderSender,
    ResultKind,
    WorkerIdentity,
)

type MailReader = Callable[
    [Endpoint, str, ReadCursor, float], Awaitable[MailboxSnapshot]
]


class EmailReadStore(Protocol):
    async def prepare_email_read(
        self, claim: Claim, identity: WorkerIdentity
    ) -> ReadPermit | None: ...
    async def finish_email_read(
        self,
        claim: Claim,
        identity: WorkerIdentity,
        permit: ReadPermit,
        result: MailboxSnapshot | FailureKind,
    ) -> None: ...


def email_preparation(store: EmailReadStore, reader: MailReader = scan) -> Preparation:
    async def prepare(claim: Claim, identity: WorkerIdentity) -> None:
        started = monotonic()
        permit = await store.prepare_email_read(claim, identity)
        if permit is None:
            return
        password = permit.password
        result: MailboxSnapshot | FailureKind = FailureKind.CREDENTIALS
        if password:
            try:
                result = await reader(
                    permit.endpoint,
                    password,
                    permit.cursor,
                    permit.budget - (monotonic() - started),
                )
            except ImapFailure as error:
                result = error.kind
        await store.finish_email_read(claim, identity, permit, result)

    return prepare


def email_handler(sender: ReminderSender, protected: tuple[str, ...] = ()) -> Handler:
    async def send(dispatch: Dispatch) -> DeliveryResult:
        notice = dispatch.payload
        if (
            not isinstance(notice, EmailNotice)
            or dispatch.batch_id is None
            or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", notice.alias)
            or not 1 <= notice.count <= 256
        ):
            return DeliveryResult(ResultKind.PERMANENT, Reason.PROTECTED_CONTENT)
        noun = "email" if notice.count == 1 else "emails"
        body = (
            notice.classification_text or f"{notice.alias}: {notice.count} new {noun}"
        )
        if len(body.encode("utf-16-le")) // 2 > 2000:
            return DeliveryResult(ResultKind.PERMANENT, Reason.PROTECTED_CONTENT)
        if any(secret and secret in body for secret in protected):
            return DeliveryResult(ResultKind.PERMANENT, Reason.PROTECTED_CONTENT)
        return await sender(dispatch.scope.chat, body)

    return send
