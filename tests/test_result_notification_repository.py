import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.bot.tools import Scope
from eshopi_agent.persistence.conversation.models import ResultNotificationRow
from eshopi_agent.persistence.conversation.result_notifications import (
    Notice,
    PostgresResultNotifications,
    register_result_notification,
)
from eshopi_agent.persistence.email.reply_models import ReplyOperationRow
from eshopi_agent.shared.conversation_views import View
from tests.fixtures.credential_store import scoped_store
from tests.fixtures.email_monitoring import isolated_database
from tests.test_scheduled_repository import run


@pytest.mark.postgres
def test_result_notice_recovery_is_only_before_dispatch() -> None:
    with isolated_database() as (url, _, _):

        async def scenario() -> None:
            scope = Scope(100, 101, 102)
            now = datetime.now(UTC)
            operation_id = uuid4()
            async with scoped_store(PostgresResultNotifications(url), url) as store:
                from eshopi_agent.persistence.tasks.models import ReceiptRow

                async with store._session.begin() as session:
                    session.add(ReceiptRow(delivery_key="notice-test"))
                    await session.flush()
                    session.add(
                        ReplyOperationRow(
                            id=operation_id,
                            receipt_key="notice-test",
                            kind="discover",
                            state="completed",
                            actor_id=scope.actor,
                            chat_id=scope.chat,
                            bot_id=scope.bot,
                            account_id=uuid4(),
                            account_generation=1,
                            mailbox="INBOX",
                            task_id=uuid4(),
                            monitor_grant_id=uuid4(),
                            created_at=now,
                            eligible_until=now + timedelta(minutes=5),
                            settled_at=now,
                        )
                    )
                    register_result_notification(
                        session, scope, "reply_operation", operation_id, "en", now
                    )
                first, other = await asyncio.gather(
                    store.claim(scope.actor, scope.bot),
                    store.claim(scope.actor, scope.bot),
                )
                claim = first or other
                assert claim is not None and (first is None or other is None)

                async def force_expired(notice_id: UUID) -> None:
                    async with store._session.begin() as session:
                        await session.execute(
                            update(ResultNotificationRow)
                            .where(ResultNotificationRow.id == notice_id)
                            .values(
                                lease_until=datetime.now(UTC) - timedelta(seconds=1)
                            )
                        )

                await force_expired(claim.id)
                recovered = await store.claim(scope.actor, scope.bot)
                assert (
                    recovered is not None
                    and recovered.id == claim.id
                    and recovered.token != claim.token
                )

                async def render(
                    session: AsyncSession, notice: Notice, clock: datetime
                ) -> View:
                    return View("Synthetic result")

                assert await store.prepare(claim, render) is None
                result = await store.prepare(recovered, render)
                assert result is not None
                assert await store.prepare(recovered, render) is None
                await force_expired(recovered.id)
                assert await store.claim(scope.actor, scope.bot) is None
                assert not await store.finish(recovered, "delivered", None, 123)
                async with store._session() as session:
                    outcome = await session.scalar(
                        select(ResultNotificationRow.state).where(
                            ResultNotificationRow.id == recovered.id
                        )
                    )
                    assert outcome == "uncertain"

        run(scenario())
