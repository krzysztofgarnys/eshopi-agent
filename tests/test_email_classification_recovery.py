from datetime import UTC, datetime, timedelta
from uuid import uuid4

from eshopi_agent.shared.rows import EmailClassificationRow
from eshopi_agent.worker.email_classification import Reason, Result
from eshopi_agent.worker.email_work_repository import begin, find_work, finish
from eshopi_agent.worker.execution import Claim


def claim() -> Claim:
    return Claim(uuid4(), uuid4(), "email_monitor", 1, uuid4())


def test_retry_budget_and_ambiguous_intent() -> None:
    now = datetime.now(UTC)
    item = EmailClassificationRow(status="pending", attempt_count=0)
    owner = claim()
    assert begin(item, owner, now)
    finish(item, Result(reason=Reason.DEFERRED), now, submitted=True)
    assert item.attempt_count == 0 and item.first_attempt_at is None
    assert item.status == "pending" and item.ready_at is None
    assert begin(item, owner, now)
    finish(item, Result(reason=Reason.TEMPORARY), now, submitted=True)
    assert item.ready_at == now + timedelta(seconds=30)
    assert not begin(item, owner, now + timedelta(seconds=29))
    assert begin(item, owner, now + timedelta(seconds=30))
    assert find_work([item], claim(), now + timedelta(seconds=61)) is None
    assert item.status == "unclassified" and item.reason == Reason.UNCERTAIN
