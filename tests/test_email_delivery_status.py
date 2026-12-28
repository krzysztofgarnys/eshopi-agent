from datetime import UTC, datetime
from uuid import uuid4

import pytest

from eshopi_agent.persistence.email.outbound_queue import StatusResult
from eshopi_agent.shared.outbound_email import LABELS, EmailState, EmailStatus
from tests.test_scheduled_repository import run
from tests.test_smtp_email_bot import ORIGIN, SCOPE, outbound_app


@pytest.mark.parametrize("state", list(EmailState))
def test_status_is_literal_read_without_model_or_confirmation(
    state: EmailState,
) -> None:
    app, proposer, outbound = outbound_app(lambda: 120, with_model=False)
    reference = uuid4()
    now = datetime.now(UTC)
    outbound.status.return_value = StatusResult(
        EmailStatus(
            id=reference,
            state=state,
            safe_reason="unexpected confidential provider data",
            created_at=now,
            updated_at=now,
            settled_at=None,
        )
    )

    async def scenario() -> None:
        response = await app.propose(
            ORIGIN, f"Check email delivery status for {reference}", 1
        )
        assert str(reference) in response.text and LABELS[state] in response.text
        assert "confidential" not in response.text
        assert "/confirm" not in response.text
        outbound.status.assert_awaited_once_with(SCOPE, reference)
        outbound.enqueue.assert_not_awaited()
        proposer.propose.assert_not_awaited()

    run(scenario())
