import asyncio
from hashlib import sha256
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.exc import SQLAlchemyError

from alembic import command
from eshopi_agent.bot.task_confirmation import Origin, PreviewReply
from eshopi_agent.bot.task_management import BAD_CONFIRMATION
from eshopi_agent.persistence.conversation.capability_gaps import PostgresCapabilityGaps
from eshopi_agent.shared.conversation_views import Scope
from tests.fixtures.credential_store import restricted_roles, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.test_capability_gap_ingress import KEY as BOT_KEY
from tests.test_capability_gap_ingress import NOW, PHRASE, service_with_mocks
from tests.test_capability_gap_ingress import SCOPE as BOT_SCOPE

SCOPE = Scope(4, 5, 6)
IDENTIFIER = "email.auto_reply"
LABEL = "Automatic email replies"
KEY = "telegram:6:5:17"


@pytest.mark.postgres
@pytest.mark.parametrize("upgrade", [False, True])
def test_fresh_and_upgraded_schema_and_database_roles(upgrade: bool) -> None:
    with isolated_database("0013_prompt_improvement" if upgrade else "head") as (
        url,
        connection,
        config,
    ):
        if upgrade:
            assert (
                connection.exec_driver_sql(
                    "SELECT to_regclass('capability_gap_observations')"
                ).scalar_one()
                is None
            )
            connection.commit()
            command.upgrade(config, "head")
        command.check(config)
        connection.commit()
        with restricted_roles(connection) as roles:
            for role, privileges in roles.items():
                expected = role == "bot"
                assert connection.exec_driver_sql(
                    "SELECT has_table_privilege(%s, 'capability_gap_observations', 'SELECT'), "
                    "has_table_privilege(%s, 'capability_gap_observations', 'INSERT'), "
                    "has_table_privilege(%s, 'capability_gap_observations', 'UPDATE, DELETE')",
                    (privileges, privileges, privileges),
                ).one() == (expected, expected, False)

            async def verify() -> None:
                async with scoped_store(
                    PostgresCapabilityGaps(url), url, roles["bot"]
                ) as store:
                    assert await store.record(SCOPE, KEY, IDENTIFIER, LABEL) == "saved"
                    assert await store.counts(SCOPE) == ((IDENTIFIER, 1),)
                async with scoped_store(
                    PostgresCapabilityGaps(url), url, roles["worker"]
                ) as worker:
                    assert await worker.counts(SCOPE) is None
                    assert (
                        await worker.record(SCOPE, KEY, IDENTIFIER, LABEL)
                        == "unverified"
                    )

            asyncio.run(verify())


@pytest.mark.postgres
def test_concurrent_replay_and_restart_keep_one_observation_per_request() -> None:
    with isolated_database() as (url, connection, _):

        async def verify() -> None:
            async with scoped_store(PostgresCapabilityGaps(url), url) as store:
                results = await asyncio.gather(
                    store.record(SCOPE, KEY, IDENTIFIER, LABEL),
                    store.record(SCOPE, KEY, IDENTIFIER, LABEL),
                )
                assert sorted(results) == ["duplicate", "saved"]
                with pytest.raises(ValueError, match="Unreviewed capability gap"):
                    await store.record(
                        SCOPE, "telegram:6:5:18", IDENTIFIER, "synthetic@example.test"
                    )
                assert (
                    await store.record(SCOPE, "telegram:6:5:18", IDENTIFIER, LABEL)
                    == "saved"
                )
            async with scoped_store(PostgresCapabilityGaps(url), url) as restarted:
                assert (
                    await restarted.record(SCOPE, KEY, IDENTIFIER, LABEL) == "duplicate"
                )
                assert await restarted.counts(SCOPE) == ((IDENTIFIER, 2),)

        asyncio.run(verify())
        rows = connection.exec_driver_sql(
            "SELECT request_digest, capability_id, capability_description, "
            "recorded_at <= clock_timestamp() FROM capability_gap_observations"
        ).all()
        assert {tuple(row) for row in rows} == {
            (sha256(key.encode()).hexdigest(), IDENTIFIER, LABEL, True)
            for key in (KEY, "telegram:6:5:18")
        }


@pytest.mark.postgres
def test_semantic_review_and_merge_preserve_original_observations_and_scope() -> None:
    with isolated_database("0014_capability_gap_observations") as (
        url,
        connection,
        config,
    ):
        connection.exec_driver_sql(
            "INSERT INTO capability_gap_observations VALUES (4,5,6,%s,%s,%s,clock_timestamp())",
            ("0" * 64, IDENTIFIER, LABEL),
        )
        connection.commit()
        command.upgrade(config, "head")
        command.check(config)
        connection.commit()
        with restricted_roles(connection) as roles:

            async def verify() -> None:
                async with scoped_store(
                    PostgresCapabilityGaps(url), url, roles["bot"]
                ) as bot:
                    key = "receipts.export.csv"
                    label = "Export receipts (CSV)"
                    alias = "invoices.export.csv"
                    assert await bot.counts(SCOPE) == ((IDENTIFIER, 1),)
                    outcomes = await asyncio.gather(
                        bot.record(SCOPE, KEY, key, label),
                        bot.record(SCOPE, KEY, key, label),
                    )
                    assert sorted(outcomes) == ["duplicate", "pending"]
                    assert (
                        await bot.record(SCOPE, KEY, "orders.import", "Import orders")
                        == "duplicate"
                    )
                    assert connection.exec_driver_sql(
                        "SELECT capability_id FROM capability_gap_categories"
                    ).scalars().all() == [key]
                    assert (
                        await bot.record(
                            SCOPE, KEY + "1", alias, "Export invoices (CSV)"
                        )
                        == "pending"
                    )
                    assert (
                        await bot.record(
                            SCOPE, KEY + "2", "orders.import", "Import orders"
                        )
                        == "pending"
                    )
                    assert await bot.counts(SCOPE) == ((IDENTIFIER, 1),)
                    with pytest.raises(SQLAlchemyError):
                        await bot.review_category(SCOPE, key, "approve")
                async with scoped_store(PostgresCapabilityGaps(url), url) as owner:
                    with pytest.raises(ValueError):
                        await owner.review_category(Scope(4, 7, 6), key, "approve")
                    await owner.review_category(SCOPE, key, "approve")
                    await owner.review_category(SCOPE, alias, "merge", key)
                    await owner.review_category(SCOPE, alias, "merge", key)
                    await owner.review_category(SCOPE, "orders.import", "reject")
                    with pytest.raises(ValueError):
                        await owner.review_category(SCOPE, "orders.import", "approve")
                    assert (
                        await owner.record(
                            SCOPE, KEY + "3", alias, "Export invoices (CSV)"
                        )
                        == "saved"
                    )
                    assert (
                        await owner.record(
                            SCOPE, KEY + "4", "orders.import", "Import orders"
                        )
                        == "rejected"
                    )
                    assert await owner.counts(SCOPE) == ((key, 3), (IDENTIFIER, 1))
                    assert await owner.counts(Scope(4, 7, 6)) == ()
                    assert len(await owner.list_categories(SCOPE)) == 3

            asyncio.run(verify())


def test_commit_error_after_insert_is_reported_as_unverified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = AsyncMock()
    session.execute.return_value.scalar_one = MagicMock(return_value=None)
    session.scalar.return_value = "inserted"
    factory = MagicMock()
    transaction = factory.begin.return_value
    transaction.__aenter__.return_value = session
    transaction.__aexit__.side_effect = SQLAlchemyError("synthetic commit failure")
    store = object.__new__(PostgresCapabilityGaps)
    monkeypatch.setattr(store, "_session", factory, raising=False)
    assert asyncio.run(store.record(SCOPE, KEY, IDENTIFIER, LABEL)) == "unverified"
    session.scalar.assert_awaited_once()


@pytest.mark.postgres
def test_confirmed_gap_is_replay_safe_across_bot_restart() -> None:
    with isolated_database() as (url, connection, _):
        with restricted_roles(connection) as roles:

            async def verify() -> None:
                async with scoped_store(
                    PostgresCapabilityGaps(url), url, roles["bot"]
                ) as store:
                    scope = BOT_SCOPE
                    origin = Origin(scope, BOT_KEY, NOW)
                    before, before_provider, _ = service_with_mocks()
                    before._gaps = store
                    preview = await before.propose(origin, PHRASE, 11)
                    previous_reply = PreviewReply(preview.text, scope.bot, scope.chat)
                    assert await store.counts(scope) == ()
                    assert (
                        "Recorded"
                        in (await before.confirm(scope, previous_reply, 12)).text
                    )
                    before_provider.propose.assert_awaited_once()

                    after, after_provider, _ = service_with_mocks()
                    after._gaps = store
                    assert (
                        await after.confirm(scope, previous_reply, 13)
                    ).text == BAD_CONFIRMATION
                    after_provider.propose.assert_not_awaited()
                    replay = await after.propose(origin, PHRASE, 11)
                    replay_reply = PreviewReply(replay.text, scope.bot, scope.chat)
                    assert (
                        "already recorded"
                        in (await after.confirm(scope, replay_reply, 14)).text
                    )
                    assert await store.counts(scope) == ((IDENTIFIER, 1),)
                    after_provider.propose.assert_awaited_once()

            asyncio.run(verify())
