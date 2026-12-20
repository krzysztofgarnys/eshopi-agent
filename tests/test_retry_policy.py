from datetime import UTC, datetime, timedelta

from eshopi_agent.worker.retry_policy import retry_at

NOW = datetime(2026, 12, 19, tzinfo=UTC)


def test_email_recovery_backoff_jitter_cap_and_provider_floor() -> None:
    assert retry_at(NOW, 1, jitter=-0.2) == NOW + timedelta(seconds=24)
    assert retry_at(NOW, 1, jitter=0.2) == NOW + timedelta(seconds=36)
    assert retry_at(NOW, 2, jitter=0) == NOW + timedelta(seconds=60)
    assert retry_at(NOW, 30_000, jitter=0.2) == NOW + timedelta(minutes=15)
    assert retry_at(NOW, 30_000, timedelta(minutes=20)) == NOW + timedelta(minutes=20)
