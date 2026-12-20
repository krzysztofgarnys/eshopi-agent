"""Enroll and fence one automatic Bot result per newly created source."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from eshopi_agent.bot.conversation_context_repository import (
    Presentation,
    View,
    bind_view,
    prepare_view,
    row_scope,
)
from eshopi_agent.bot.tools import Scope
from eshopi_agent.shared.conversational_replies import ResultNotificationRow
from eshopi_agent.shared.database import PostgresStore, database_now
from eshopi_agent.shared.email_recovery import ONGOING, SUCCESS
from eshopi_agent.shared.email_reply import ReplyOperationRow
from eshopi_agent.shared.rows import OutboundJobRow, RecoveryEpisodeRow

NOTICE_LEASE = timedelta(seconds=45)


def enroll(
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
        row_type = ResultNotificationRow
        operation = (
            select(ReplyOperationRow.settled_at)
            .where(
                ReplyOperationRow.id == row_type.source_id,
                row_type.source_kind == "reply_operation",
            )
            .scalar_subquery()
        )
        delivery = (
            select(OutboundJobRow.settled_at)
            .where(
                OutboundJobRow.id == row_type.source_id,
                row_type.source_kind == "reply_delivery",
            )
            .scalar_subquery()
        )
        prior = aliased(ResultNotificationRow)
        outage = (
            select(RecoveryEpisodeRow.first_failed_at)
            .where(
                RecoveryEpisodeRow.id == row_type.source_id,
                row_type.source_kind == ONGOING,
            )
            .scalar_subquery()
        )
        recovery = (
            select(RecoveryEpisodeRow.recovered_at)
            .join(prior, prior.source_id == RecoveryEpisodeRow.id)
            .where(
                RecoveryEpisodeRow.id == row_type.source_id,
                row_type.source_kind == SUCCESS,
                prior.source_kind == ONGOING,
                prior.state.in_(("delivered", "failed", "uncertain")),
            )
            .scalar_subquery()
        )
        ready = func.coalesce(operation, delivery, outage, recovery)
        async with self._session.begin() as session:
            now = await database_now(session)
            scope = [row_type.actor_id == actor, row_type.bot_id == bot]
            if not self._replies:
                scope.append(row_type.source_kind.in_((ONGOING, SUCCESS)))
            expired = (
                await session.scalars(
                    select(row_type)
                    .where(
                        *scope,
                        row_type.state == "dispatching",
                        row_type.lease_until <= now,
                    )
                    .order_by(row_type.lease_until)
                    .limit(10)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for item in expired:
                self._settle(item, now, "uncertain", "dispatch_unverified")
            row = await session.scalar(
                select(row_type)
                .where(
                    *scope,
                    row_type.dispatch_at.is_(None),
                    or_(
                        row_type.state == "pending",
                        and_(row_type.state == "claimed", row_type.lease_until <= now),
                    ),
                    ready.is_not(None),
                )
                .order_by(ready, row_type.id)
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
    def _settle(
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
                self._settle(row, now, "failed", "source_unavailable")
                return None
            presentation = (
                Presentation(view.text)
                if notice.kind in {ONGOING, SUCCESS}
                else prepare_view(session, notice.scope, view, notice.locale, now)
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
                await bind_view(session, row.view_id, notice.scope, message_id)
            self._settle(row, await database_now(session), state, reason)
            return True
