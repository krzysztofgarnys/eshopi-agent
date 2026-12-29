import asyncio

import pytest

from eshopi_agent.persistence.conversation.capability_gaps import PostgresCapabilityGaps
from eshopi_agent.shared.capability_gaps import GAP_DESCRIPTIONS
from eshopi_agent.shared.conversation_views import Scope
from tests.fixtures.credential_store import scoped_store
from tests.fixtures.email_monitoring import isolated_database


@pytest.mark.postgres
def test_group_counts_are_scoped_sorted_and_report_read_failure() -> None:
    with isolated_database() as (url, connection, _):

        async def verify() -> None:
            async with scoped_store(PostgresCapabilityGaps(url), url) as store:
                scope = Scope(4, 5, 6)
                alternate_scopes = (Scope(99, 5, 6), Scope(4, 99, 6), Scope(4, 5, 99))
                email = "email.auto_reply"
                allegro = "allegro.stock_sync"
                assert await store.counts(scope) == ()
                for number, (owner, capability) in enumerate(
                    (
                        (scope, email),
                        (scope, allegro),
                        *((other, email) for other in alternate_scopes),
                    ),
                    start=1,
                ):
                    assert (
                        await store.record(
                            owner,
                            f"telegram:{owner.bot}:{owner.chat}:{number}",
                            capability,
                            GAP_DESCRIPTIONS[capability],
                        )
                        == "saved"
                    )
                assert await store.counts(scope) == ((allegro, 1), (email, 1))
                assert (
                    await store.record(
                        scope, "telegram:6:5:10", email, GAP_DESCRIPTIONS[email]
                    )
                    == "saved"
                )
                assert (
                    await store.record(
                        scope, "telegram:6:5:10", email, GAP_DESCRIPTIONS[email]
                    )
                    == "duplicate"
                )
                assert await store.counts(scope) == ((email, 2), (allegro, 1))
                for other in alternate_scopes:
                    assert await store.counts(other) == ((email, 1),)

        asyncio.run(verify())
        connection.exec_driver_sql("DROP TABLE capability_gap_observations")
        connection.commit()

        async def verify_unavailable() -> None:
            async with scoped_store(PostgresCapabilityGaps(url), url) as store:
                assert await store.counts(Scope(4, 5, 6)) is None

        asyncio.run(verify_unavailable())
