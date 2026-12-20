"""Backoff for monitored email recovery."""

from datetime import datetime, timedelta
from random import uniform

INITIAL_SECONDS = 30
MAX_SECONDS = 900


def retry_at(
    now: datetime,
    failures: int,
    provider_delay: timedelta = timedelta(),
    *,
    jitter: float | None = None,
) -> datetime:
    nominal = min(MAX_SECONDS, INITIAL_SECONDS * 2 ** min(5, max(0, failures - 1)))
    variation = uniform(-0.2, 0.2) if jitter is None else jitter
    delay = timedelta(seconds=min(MAX_SECONDS, nominal * (1 + variation)))
    return now + max(delay, provider_delay)
