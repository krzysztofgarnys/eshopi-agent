"""Enroll and fence one automatic Bot result per newly created source."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, func, insert, or_, select
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from eshopi_agent.persistence.conversation.context import (
    bind_view_to_message,
    row_scope,
    stage_conversation_view,
)
from eshopi_agent.persistence.conversation.models import ResultNotificationRow
from eshopi_agent.persistence.database import PostgresStore, database_now
from eshopi_agent.persistence.email.monitoring_models import RecoveryEpisodeRow
from eshopi_agent.persistence.email.outbound_models import OutboundJobRow
from eshopi_agent.persistence.email.reply_models import ReplyOperationRow
from eshopi_agent.shared.conversation_views import Presentation, Scope, View
from eshopi_agent.shared.email_recovery import ONGOING, SUCCESS

NOTICE_LEASE = timedelta(seconds=45)


def register_result_notification(
    session: AsyncSession,
    scope: Scope,
    kind: str,
    source_id: UUID,
    locale: str,
    now: datetime,
) -> None:
    session.add(
        ResultNotificationRow(
            id=uuid4(),
            source_kind=kind,
            source_id=source_id,
            actor_id=scope.actor,
            chat_id=scope.chat,
            bot_id=scope.bot,
            locale=locale,
            state="pending",
            created_at=now,
        )
    )


async def register_recovery_notification(
    session: AsyncSession, episode: RecoveryEpisodeRow, kind: str, now: datetime
) -> None:
    await session.execute(
        insert(ResultNotificationRow)
        .inline()
        .values(
            id=uuid4(),
            source_kind=kind,
            source_id=episode.id,
            actor_id=episode.actor_id,
            bot_id=episode.bot_id,
            chat_id=episode.chat_id,
            locale="en",
            state="pending",
            created_at=now,
        )
    )


@dataclass(frozen=True)
class Notice:
    id: UUID
    token: UUID
    scope: Scope
    kind: str
    source_id: UUID
    locale: str


type RenderResult = Callable[[AsyncSession, Notice, datetime], Awaitable[View | None]]


class PostgresResultNotifications(PostgresStore):
    def __init__(self, url: URL, *, replies: bool = True) -> None:
        super().__init__(url)
        self._replies = replies

    async def claim(self, actor: int, bot: int) -> Notice | None:
        """Settle expired dispatches and lease one eligible undelivered result."""
        notification = ResultNotificationRow
        operation = (
            select(ReplyOperationRow.settled_at)
            .where(
                ReplyOperationRow.id == notification.source_id,
                notification.source_kind == "reply_operation",
            )
            .scalar_subquery()
        )
        delivery = (
            select(OutboundJobRow.settled_at)
            .where(
                OutboundJobRow.id == notification.source_id,
                notification.source_kind == "reply_delivery",
            )
            .scalar_subquery()
        )
        outage_notice = aliased(ResultNotificationRow)
        outage = (
            select(RecoveryEpisodeRow.first_failed_at)
            .where(
                RecoveryEpisodeRow.id == notification.source_id,
                notification.source_kind == ONGOING,
            )
            .scalar_subquery()
        )
        recovery = (
            select(RecoveryEpisodeRow.recovered_at)
            .join(outage_notice, outage_notice.source_id == RecoveryEpisodeRow.id)
            .where(
                RecoveryEpisodeRow.id == notification.source_id,
                notification.source_kind == SUCCESS,
                outage_notice.source_kind == ONGOING,
                outage_notice.state.in_(("delivered", "failed", "uncertain")),
            )
            .scalar_subquery()
        )
        ready = func.coalesce(operation, delivery, outage, recovery)
        async with self._session.begin() as session:
            now = await database_now(session)
            scope = [notification.actor_id == actor, notification.bot_id == bot]
            if not self._replies:
                scope.append(notification.source_kind.in_((ONGOING, SUCCESS)))
            expired = (
                await session.scalars(
                    select(notification)
                    .where(
                        *scope,
                        notification.state == "dispatching",
                        notification.lease_until <= now,
                    )
                    .order_by(notification.lease_until)
                    .limit(10)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for item in expired:
                self._settle_notification(item, now, "uncertain", "dispatch_unverified")
            row = await session.scalar(
                select(notification)
                .where(
                    *scope,
                    notification.dispatch_at.is_(None),
                    or_(
                        notification.state == "pending",
                        and_(
                            notification.state == "claimed",
                            notification.lease_until <= now,
                        ),
                    ),
                    ready.is_not(None),
                )
                .order_by(ready, notification.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if row is None:
                return None
            token = uuid4()
            row.state, row.claim_token, row.lease_until = (
                "claimed",
                token,
                now + NOTICE_LEASE,
            )
            return Notice(
                row.id,
                token,
                row_scope(row),
                row.source_kind,
                row.source_id,
                row.locale,
            )

    @staticmethod
    def _settle_notification(
        row: ResultNotificationRow,
        now: datetime,
        state: str,
        reason: str | None,
    ) -> None:
        row.state, row.safe_reason, row.settled_at = state, reason, now
        row.claim_token = None
        row.lease_until = None

    async def prepare(
        self, notice: Notice, render: RenderResult
    ) -> Presentation | None:
        """Load and render the authorized result, then record dispatch intent."""
        async with self._session.begin() as session:
            now = await database_now(session)
            view = await render(session, notice, now)
            row = await session.get(
                ResultNotificationRow, notice.id, with_for_update=True
            )
            now = await database_now(session)
            if (
                row is None
                or row_scope(row) != notice.scope
                or row.state != "claimed"
                or row.claim_token != notice.token
                or row.dispatch_at is not None
                or row.lease_until is None
                or row.lease_until <= now
            ):
                return None
            if view is None:
                self._settle_notification(row, now, "failed", "source_unavailable")
                return None
            presentation = (
                Presentation(view.text)
                if notice.kind in {ONGOING, SUCCESS}
                else stage_conversation_view(
                    session, notice.scope, view, notice.locale, now
                )
            )
            row.state, row.dispatch_at, row.view_id = (
                "dispatching",
                now,
                presentation.view_id,
            )
            return presentation

    async def finish(
        self,
        notice: Notice,
        state: str,
        reason: str | None,
        message_id: int | None = None,
    ) -> bool:
        """Settle the fenced dispatch and bind its verified Telegram message."""
        async with self._session.begin() as session:
            row = await session.get(
                ResultNotificationRow, notice.id, with_for_update=True
            )
            if (
                row is None
                or row_scope(row) != notice.scope
                or row.state != "dispatching"
                or row.claim_token != notice.token
                or row.dispatch_at is None
            ):
                return False
            if (
                state == "delivered"
                and row.view_id is not None
                and message_id is not None
            ):
                await bind_view_to_message(
                    session, row.view_id, notice.scope, message_id
                )
            self._settle_notification(row, await database_now(session), state, reason)
            return True
