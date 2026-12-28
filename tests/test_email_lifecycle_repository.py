import asyncio
from uuid import uuid4

import pytest
from sqlalchemy.engine import URL

from eshopi_agent.persistence.email.accounts import PostgresEmailAccounts
from eshopi_agent.persistence.tasks.task_commands import PostgresTaskStore
from eshopi_agent.shared.email_accounts import AccountConfig
from eshopi_agent.shared.tasks import (
    Change,
    Definition,
    Frequency,
    OutcomeKind,
    ReminderScope,
    Schedule,
)
from eshopi_agent.worker.credential_crypto import CredentialCipher
from tests.fixtures.credential_store import TEST_KEY
from tests.test_scheduled_repository import identity, key, run
from tests.test_scheduled_repository import url as url

pytestmark = pytest.mark.postgres


def test_concurrent_provisioning_has_one_winner(url: URL) -> None:
    async def scenario() -> None:
        cipher = CredentialCipher(TEST_KEY)
        suffix = uuid4().hex[:12]
        host = f"{suffix}.example.test"
        first = AccountConfig.parse(f"shop-{suffix}", host, None, "user")
        second = AccountConfig.parse(f"other-{suffix}", host.upper() + ".", 993, "user")
        async with (
            PostgresEmailAccounts(url) as left,
            PostgresEmailAccounts(url) as right,
        ):
            assert (
                sum(
                    await asyncio.gather(
                        left.provision(first, "left-test-password", cipher),
                        right.provision(second, "right-test-password", cipher),
                    )
                )
                == 1
            )

    run(scenario())


def test_account_provisioning_collision_and_monitor_lifecycle(url: URL) -> None:
    async def scenario() -> None:
        cipher = CredentialCipher(TEST_KEY)
        suffix = uuid4().hex[:12]
        who = identity()
        async with (
            PostgresEmailAccounts(url) as accounts,
            PostgresTaskStore(url) as tasks,
        ):
            config = AccountConfig.parse(
                f"shop-{suffix}", f"{suffix}.example.test", None, "user"
            )
            assert await accounts.provision(config, "test-password", cipher)
            target = await tasks.email_account(config.alias)
            assert target is not None
            assert not await accounts.provision(
                AccountConfig.parse(
                    f"alt-{suffix}",
                    config.host.upper() + ".",
                    993,
                    "user",
                ),
                "test-password",
                cipher,
            )
            definition = Definition(
                config.alias, "", Schedule(Frequency.INTERVAL, 1), target
            )
            scope = ReminderScope(who.actor, who.bot, who.actor, target)
            created = await tasks.create(who.actor, key(), definition, scope=scope)
            assert created.kind == OutcomeKind.CREATED and created.task_id is not None
            assert (
                await tasks.create(who.actor, key(), definition, scope=scope)
            ).kind == OutcomeKind.CONFLICT
            assert (
                await tasks.change(who.actor, key(), created.task_id, Change.PAUSE)
            ).kind == OutcomeKind.UPDATED
            assert await accounts.set_enabled(config.alias, False)
            assert await accounts.set_enabled(config.alias, True)
            assert (
                await tasks.change(
                    who.actor, key(), created.task_id, Change.RESUME, scope=scope
                )
            ).kind == OutcomeKind.SCOPE_CHANGED
            renewed = await tasks.email_account(config.alias)
            assert renewed is not None and renewed.generation > target.generation
            assert (
                await tasks.change(
                    who.actor,
                    key(),
                    created.task_id,
                    Change.RESUME,
                    scope=ReminderScope(who.actor, who.bot, who.actor, renewed),
                )
            ).kind == OutcomeKind.UPDATED
            assert (
                await tasks.change(who.actor, key(), created.task_id, Change.DELETE)
            ).kind == OutcomeKind.DELETED

    run(scenario())
