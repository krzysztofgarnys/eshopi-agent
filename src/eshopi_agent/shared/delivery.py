"""Transport-independent outcomes of scheduled delivery."""

from dataclasses import dataclass, field
from datetime import timedelta
from enum import StrEnum

MAX_ATTEMPTS = 3
RETRY_WINDOW = timedelta(minutes=10)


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
