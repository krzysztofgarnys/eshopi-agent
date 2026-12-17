from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import update
from sqlalchemy.exc import ProgrammingError

from eshopi_agent.bot.task_repository import PostgresTaskStore
from eshopi_agent.bot.tools import Scope
from eshopi_agent.shared.rows import TaskRow
from eshopi_agent.shared.tasks import (
    Change,
    Definition,
    DeliveryState,
    Frequency,
    OutcomeKind,
    ReminderScope,
    Schedule,
    Task,
)
from eshopi_agent.worker.credential_crypto import CredentialCipher
from eshopi_agent.worker.email_accounts import AccountConfig, PostgresEmailAccounts
from eshopi_agent.worker.email_imap import MailboxSnapshot
from eshopi_agent.worker.execution import WorkerIdentity
from eshopi_agent.worker.outbound_email_repository import PostgresOutboundWorker
from eshopi_agent.worker.repository import PostgresScheduledStore
from tests.fixtures.credential_store import TEST_KEY, scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.fixtures.outbound_email import configured_queue
from tests.test_scheduled_repository import run

pytestmark = pytest.mark.postgres


def test_restricted_roles_preserve_bot_confirmation_and_deny_private_fields() -> None:
    with isolated_database() as (url, connection, _):
        schema = connection.exec_driver_sql("SELECT current_schema()").scalar_one()
        suffix = uuid4().hex[:12]
        roles = {
            kind: f"credential_{kind}_{suffix}"
            for kind in ("bot", "worker", "credential_operator", "account_lock")
        }
        for role in roles.values():
            connection.exec_driver_sql(f"CREATE ROLE {role} NOLOGIN")
        # Apply the deployment grants to the isolated schema and unique test roles.
        grants = Path("docs/credential-store-grants.sql").read_text(encoding="utf-8")
        grants = grants.replace("BEGIN;", "").replace("COMMIT;", "")
        grants = grants.replace("SCHEMA public", f"SCHEMA {schema}").replace(
            "public.", f"{schema}."
        )
        for kind, role in roles.items():
            grants = grants.replace(f"eshopi_{kind}", role)
        connection.exec_driver_sql(grants)
        connection.commit()
        try:

            async def scenario() -> None:
                async with (
                    scoped_store(
                        PostgresEmailAccounts(url), url, roles["credential_operator"]
                    ) as accounts,
                    scoped_store(PostgresTaskStore(url), url, roles["bot"]) as bot,
                ):
                    assert await accounts.provision(
                        AccountConfig.parse(
                            "shop", "shop.example.test", None, "sensitive-login"
                        ),
                        "sensitive-password",
                        CredentialCipher(TEST_KEY),
                    )
                    assert await accounts.set_enabled("shop", False)
                    assert await accounts.set_enabled("shop", True)
                    for alias in ("unused", "disabled", "other-owner"):
                        assert await accounts.provision(
                            AccountConfig.parse(
                                alias, f"{alias}.example.test", 1993, "sensitive-login"
                            ),
                            "sensitive-password",
                            CredentialCipher(TEST_KEY),
                        )
                    assert await accounts.set_enabled("disabled", False)
                    other = await bot.email_account("other-owner")
                    assert other is not None
                    assert (
                        await bot.create(
                            3,
                            "permission-other-owner",
                            Definition(
                                "Other owner's monitor",
                                "",
                                Schedule(Frequency.INTERVAL, 1),
                                other,
                            ),
                            scope=ReminderScope(3, 2, 3, other),
                        )
                    ).kind == OutcomeKind.CREATED
                    account = await bot.email_account("shop")
                    assert account is not None
                    scope = ReminderScope(1, 2, 1, account)
                    outcome = await bot.create(
                        1,
                        "permission-create",
                        Definition(
                            "shop", "", Schedule(Frequency.INTERVAL, 1), account
                        ),
                        scope=scope,
                    )
                    assert (
                        outcome.kind == OutcomeKind.CREATED
                        and outcome.task_id is not None
                    )
                    assert len(await bot.list(1)) == 1
                    listing = (await bot.list_email_accounts(scope)).accounts
                    assert [item.alias for item in listing] == [
                        "disabled",
                        "other-owner",
                        "shop",
                        "unused",
                    ]
                    disabled, other_owner, shop, unused = listing
                    assert not disabled.enabled and not disabled.monitors
                    assert unused.enabled and not unused.monitors
                    assert not other_owner.monitors
                    assert (shop.host, shop.port) == ("shop.example.test", 993)
                    (monitor,) = shop.monitors
                    assert monitor.delivery == DeliveryState.AUTHORIZED
                    assert not monitor.classification
                    scoped = (
                        await bot.list_email_accounts(ReminderScope(1, 2, 9))
                    ).accounts
                    assert scoped[2].monitors[0].delivery == DeliveryState.UNAUTHORIZED
                    async with scoped_store(
                        PostgresScheduledStore(url, CredentialCipher(TEST_KEY)),
                        url,
                        roles["worker"],
                    ) as worker:
                        async with worker._session.begin() as session:
                            await session.execute(
                                update(TaskRow)
                                .where(TaskRow.id == outcome.task_id)
                                .values(
                                    next_due_at=datetime.now(UTC) - timedelta(seconds=2)
                                )
                            )
                        identity = WorkerIdentity(1, 2)
                        assert await worker.materialize(identity) == 1
                        claim = await worker.claim(identity)
                        assert claim is not None
                        permit = await worker.prepare_email_read(claim, identity)
                        assert (
                            permit is not None
                            and permit.password == "sensitive-password"
                        )
                        await worker.finish_email_read(
                            claim, identity, permit, MailboxSnapshot(7, 42)
                        )
                    current = await bot.resolve(1, outcome.task_id)
                    assert isinstance(current, Task) and current.grant_id is not None
                    assert (
                        await bot.set_classification(
                            1,
                            "permission-enable-ai",
                            outcome.task_id,
                            current.grant_id,
                            True,
                            scope,
                        )
                    ).kind == OutcomeKind.UPDATED
                    active = (
                        (await bot.list_email_accounts(scope)).accounts[2].monitors[0]
                    )
                    assert active.classification
                    assert active.delivery == DeliveryState.AUTHORIZED
                    assert await accounts.set_enabled("shop", False)
                    assert await accounts.set_enabled("shop", True)
                    stale = (
                        (await bot.list_email_accounts(scope)).accounts[2].monitors[0]
                    )
                    assert stale.reauthorization_required
                    assert stale.delivery == DeliveryState.UNAUTHORIZED
                    assert (
                        await bot.change(
                            1, "permission-pause", outcome.task_id, Change.PAUSE
                        )
                    ).kind == OutcomeKind.UPDATED

            async def outbound_scenario() -> None:
                async with (
                    configured_queue(
                        url, roles["credential_operator"], roles["bot"]
                    ) as (queue, email, cipher),
                    scoped_store(
                        PostgresOutboundWorker(url), url, roles["worker"]
                    ) as worker,
                ):
                    scope = Scope(1, 1, 2)
                    queued = await queue.enqueue(scope, "telegram:2:1:100", email)
                    assert queued.id is not None
                    assert (await queue.status(scope, queued.id)).status is not None
                    claim = await worker.claim(1, 2)
                    assert claim is not None
                    assert await worker.prepare(claim, cipher) is not None
                    assert await worker.permit(claim)
                    assert await worker.finish(claim, "accepted", permitted=True)
                    status = (await queue.status(scope, queued.id)).status
                    assert status is not None and status.state == "accepted"

            run(scenario())
            run(outbound_scenario())
            # Every attempt uses a new savepoint so a denial cannot mask another permission.
            for query in (
                "SELECT login FROM email_accounts",
                "UPDATE email_accounts SET login = 'changed'",
                "UPDATE email_accounts SET host = host, port = port",
                "SELECT ciphertext FROM credential_records",
                "UPDATE credential_records SET ciphertext = ciphertext",
                "SELECT encryption_key_check FROM credential_key_checks",
                "SELECT summary FROM email_classifications",
                "SELECT login FROM email_smtp_profiles",
                "SELECT host FROM email_smtp_profiles",
                "SELECT subject FROM outbound_email_payloads",
                "SELECT phase FROM outbound_email_attempts",
                "UPDATE email_smtp_profiles SET enabled = false",
                "UPDATE outbound_email_jobs SET state = 'accepted'",
            ):
                with pytest.raises(ProgrammingError), connection.begin_nested():
                    connection.exec_driver_sql(f"SET LOCAL ROLE {roles['bot']}")
                    connection.exec_driver_sql(query)
            with pytest.raises(ProgrammingError), connection.begin_nested():
                connection.exec_driver_sql(
                    f"SET LOCAL ROLE {roles['credential_operator']}"
                )
                connection.exec_driver_sql("SELECT * FROM lock_email_account(NULL)")
            with pytest.raises(ProgrammingError), connection.begin_nested():
                connection.exec_driver_sql(
                    f"SET LOCAL ROLE {roles['credential_operator']}"
                )
                connection.exec_driver_sql("SELECT summary FROM email_classifications")
            with pytest.raises(ProgrammingError), connection.begin_nested():
                connection.exec_driver_sql(
                    f"SET LOCAL ROLE {roles['credential_operator']}"
                )
                connection.exec_driver_sql("SELECT body FROM outbound_email_payloads")
            with pytest.raises(ProgrammingError), connection.begin_nested():
                connection.exec_driver_sql(f"SET LOCAL ROLE {roles['worker']}")
                connection.exec_driver_sql("UPDATE email_accounts SET id = id")
        finally:
            connection.rollback()
            for role in roles.values():
                connection.exec_driver_sql(f"DROP OWNED BY {role}")
                connection.exec_driver_sql(f"DROP ROLE {role}")
            connection.commit()
