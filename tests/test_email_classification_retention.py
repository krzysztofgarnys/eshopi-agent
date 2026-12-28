from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from eshopi_agent.persistence.email.classification import (
    SUMMARY_RETENTION,
    settle_classification_item,
)
from eshopi_agent.persistence.email.monitoring_models import EmailClassificationRow
from eshopi_agent.shared.classification import Category, Reason, Result

pytestmark = pytest.mark.parametrize(
    "category", [Category.IMPORTANT, Category.RESPONSE]
)


def test_summary_expiry_is_exactly_thirty_days(category: Category) -> None:
    now = datetime.now(UTC)
    item = EmailClassificationRow(
        status="pending", attempt_count=0, attempt_token=uuid4()
    )
    settle_classification_item(
        item, Result(category, "A vendor reports a short delay."), now
    )
    assert SUMMARY_RETENTION == timedelta(days=30)
    assert item.summary_expires_at == now + timedelta(days=30)
    assert item.status == "classified" and item.category == category.value
    assert item.attempt_token is None
    settle_classification_item(item, Result(category, reason=Reason.WITHHELD), now)
    assert item.summary is None and item.summary_expires_at is None
