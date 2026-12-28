"""Route authorized occurrences and apply transport-independent delivery policy."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from time import monotonic
from typing import Protocol
from uuid import UUID

from eshopi_agent.shared.tasks import ReminderScope

LOG = logging.getLogger(__name__)
OWNERSHIP_SECONDS = 30
SEND_SECONDS = 10
RETRY_WINDOW = timedelta(minutes=10)
MAX_ATTEMPTS = 3


class ResultKind(StrEnum):
    DELIVERED = "delivered"
    TEMPORARY = "temporary_rejection"
    PERMANENT = "permanent_rejection"
    UNCERTAIN = "uncertain"


class Reason(StrEnum):
    RATE_LIMITED = "rate_limited"
    REJECTED = "rejected"
    DELIVERY_UNKNOWN = "delivery_unknown"
    DISPATCH_EXPIRED = "dispatch_expired"
    RETRY_EXHAUSTED = "retry_exhausted"
    GRANT_REVOKED = "grant_revoked"
    SCOPE_DENIED = "scope_denied"
    UNSUPPORTED_TYPE = "unsupported_type"
    SUPERSEDED = "superseded_or_late"
    SCHEDULE_INVALID = "schedule_invalid"
    PROTECTED_CONTENT = "protected_content"


@dataclass(frozen=True)
class DeliveryResult:
    kind: ResultKind
    reason: Reason | None = None
    reference: str | None = field(default=None, repr=False)
    retry_after: timedelta = timedelta()


@dataclass(frozen=True)
class WorkerIdentity:
    actor: int
    bot: int


@dataclass(frozen=True)
class Claim:
    occurrence_id: UUID
    task_id: UUID
    task_type: str
    actor: int
    token: UUID


@dataclass(frozen=True)
class Dispatch:
    claim: Claim
    scope: ReminderScope
    payload: object = field(repr=False)
    attempt: int
    budget_seconds: float
    batch_id: UUID | None = None


type Handler = Callable[[Dispatch], Awaitable[DeliveryResult]]
type Preparation = Callable[[Claim, WorkerIdentity], Awaitable[None]]
type ReminderSender = Callable[[int, str], Awaitable[DeliveryResult]]


class ExecutionStore(Protocol):
    async def claim(self, identity: WorkerIdentity) -> Claim | None: ...
    async def permit(
        self, claim: Claim, identity: WorkerIdentity, registered: bool
    ) -> Dispatch | None: ...
    async def finish(self, dispatch: Dispatch, result: DeliveryResult) -> bool: ...


def next_retry(
    first_attempt: datetime, now: datetime, number: int, provider_delay: timedelta
) -> datetime | None:
    if number >= MAX_ATTEMPTS:
        return None
    delay = timedelta(seconds=30) if number == 1 else timedelta(minutes=2)
    delay = max(delay, provider_delay)
    if delay >= first_attempt + RETRY_WINDOW - now:
        return None
    return now + delay


def reminder_handler(sender: ReminderSender, protected: tuple[str, ...]) -> Handler:
    async def send(dispatch: Dispatch) -> DeliveryResult:
        body = dispatch.payload
        if not isinstance(body, str) or any(
            value and value in body for value in protected
        ):
            return DeliveryResult(ResultKind.PERMANENT, Reason.PROTECTED_CONTENT)
        return await sender(dispatch.scope.chat, body)

    return send


async def execute_one(
    store: ExecutionStore,
    identity: WorkerIdentity,
    handlers: Mapping[str, Handler],
    stop: asyncio.Event,
    preparations: Mapping[str, Preparation] | None = None,
) -> bool:
    if stop.is_set():
        return False
    claim = await store.claim(identity)
    if claim is None:
        return False
    if stop.is_set():
        # No intent exists. An expired pre-send claim can be recovered.
        return True
    handler = handlers.get(claim.task_type)
    if handler is not None and preparations is not None:
        prepare_claim = preparations.get(claim.task_type)
        if prepare_claim is not None:
            await prepare_claim(claim, identity)
            if stop.is_set():
                return True
    intent_requested_at = monotonic()
    dispatch_intent = await store.permit(claim, identity, handler is not None)
    if dispatch_intent is None or handler is None:
        return True
    # Charge all time since the permit request against the local budget. The durable
    # deadline is also enforced independently by the repository.
    remaining_send_seconds = dispatch_intent.budget_seconds - (
        monotonic() - intent_requested_at
    )
    delivery_result = DeliveryResult(ResultKind.UNCERTAIN, Reason.DISPATCH_EXPIRED)
    if remaining_send_seconds > 0:
        try:
            async with asyncio.timeout(min(SEND_SECONDS, remaining_send_seconds)):
                delivery_result = await handler(dispatch_intent)
        except Exception:
            # Handler failures after intent may have crossed the provider boundary.
            delivery_result = DeliveryResult(
                ResultKind.UNCERTAIN, Reason.DELIVERY_UNKNOWN
            )
    result_recorded = await store.finish(dispatch_intent, delivery_result)
    LOG.info(
        "actor=%s task=%s occurrence=%s attempt=%s operation=dispatch result=%s",
        claim.actor,
        claim.task_id,
        claim.occurrence_id,
        dispatch_intent.attempt,
        delivery_result.kind.value if result_recorded else "unverified",
    )
    return True
