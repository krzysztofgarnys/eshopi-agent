"""Short-lived, typed anchors for private Telegram interactions."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import delete, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.bot.tools import Scope
from eshopi_agent.shared.conversational_replies import (
    ConversationContextRow,
    ConversationScope,
    ConversationViewRow,
)
from eshopi_agent.shared.database import PostgresStore, database_now
from eshopi_agent.shared.rows import ReceiptRow

CONTEXT_LIFETIME = timedelta(hours=24)
CALLBACK_PREFIX = "r11:"


def scope_key(scope: Scope) -> tuple[int, int, int]:
    return scope.actor, scope.chat, scope.bot


def row_scope(row: ConversationScope) -> Scope:
    return Scope(row.actor_id, row.chat_id, row.bot_id)


@dataclass(frozen=True)
class Target:
    kind: str
    id: UUID
    revision: int | None = None

    def fields(self) -> dict[str, object]:
        return {"kind": self.kind, "id": str(self.id), "revision": self.revision}

    @classmethod
    def parse(cls, values: dict[str, object]) -> "Target":
        kind, revision = values.get("kind"), values.get("revision")
        if not isinstance(kind, str) or (
            revision is not None and type(revision) is not int
        ):
            raise ValueError("Invalid conversation reference")
        return cls(kind, UUID(str(values["id"])), revision)


@dataclass(frozen=True)
class Button:
    label: str
    token: str


@dataclass(frozen=True)
class Presentation:
    text: str = field(repr=False)
    view_id: UUID | None = None
    buttons: tuple[Button, ...] = ()


@dataclass(frozen=True)
class View:
    text: str = field(repr=False)
    targets: tuple[Target, ...] = ()
    actions: tuple[tuple[str, str, Target], ...] = ()
    deadline: datetime | None = None


def prepare_view(
    session: AsyncSession, scope: Scope, view: View, locale: str, now: datetime
) -> Presentation:
    if not view.targets:
        return Presentation(view.text)
    view_id = uuid4()
    buttons = tuple(
        Button(label, CALLBACK_PREFIX + uuid4().hex) for label, _, _ in view.actions
    )
    session.add(
        ConversationViewRow(
            id=view_id,
            actor_id=scope.actor,
            chat_id=scope.chat,
            bot_id=scope.bot,
            references=[target.fields() for target in view.targets],
            actions=[
                {"token": button.token, "action": action, "target": target.fields()}
                for button, (_, action, target) in zip(
                    buttons, view.actions, strict=True
                )
            ],
            expires_at=min(
                view.deadline or now + CONTEXT_LIFETIME, now + CONTEXT_LIFETIME
            ),
            locale=locale,
        )
    )
    return Presentation(view.text, view_id, buttons)


async def bind_view(
    session: AsyncSession, view_id: UUID, scope: Scope, message_id: int
) -> None:
    row = await session.get(ConversationViewRow, view_id, with_for_update=True)
    if (
        row is not None
        and row_scope(row) == scope
        and row.message_id is None
        and type(message_id) is int
        and 0 < message_id <= 2**63 - 1
    ):
        row.message_id = message_id


class ClarificationUnavailable(Exception):
    """The interaction requires a prompt that is no longer active."""


class PostgresConversationContext(PostgresStore):
    async def accept(
        self,
        scope: Scope,
        key: str,
        update_id: int,
        locale: str | None,
        *,
        required_clarification: str | None = None,
    ) -> tuple[int, Target | None, str | None, str] | None:
        if not 0 <= update_id <= 2**63 - 1:
            return None
        async with self._session.begin() as session:
            now = await database_now(session)
            if required_clarification is None:
                await session.execute(
                    insert(ConversationContextRow)
                    .values(
                        actor_id=scope.actor,
                        chat_id=scope.chat,
                        bot_id=scope.bot,
                        locale=locale or "en",
                        revision=1,
                        update_id=-1,
                        expires_at=now,
                    )
                    .on_conflict_do_nothing()
                )
            row = await session.get(
                ConversationContextRow, scope_key(scope), with_for_update=True
            )
            event_key = "ctx:" + sha256(key.encode()).hexdigest()
            if required_clarification is not None and (
                row is None
                or row.expires_at <= now
                or row.clarification != required_clarification
            ):
                if await session.get(ReceiptRow, event_key) is not None:
                    return None
                raise ClarificationUnavailable
            assert row is not None
            active = row.expires_at > now
            if active and row.update_id >= update_id:
                return None
            accepted = await session.scalar(
                insert(ReceiptRow)
                .values(delivery_key=event_key)
                .on_conflict_do_nothing()
                .returning(ReceiptRow.delivery_key)
            )
            if accepted is None:
                return None
            if not active:
                row.focus = None
                row.clarification = None
            row.locale = locale or (row.locale if active else "en")
            row.revision += 1
            row.update_id = update_id
            row.expires_at = now + CONTEXT_LIFETIME
            focus = Target.parse(row.focus) if row.focus is not None else None
            return row.revision, focus, row.clarification, row.locale

    async def set_focus(
        self,
        scope: Scope,
        revision: int,
        target: Target,
        clarification: str | None = None,
    ) -> None:
        async with self._session.begin() as session:
            row = await session.get(
                ConversationContextRow, scope_key(scope), with_for_update=True
            )
            if (
                row is not None
                and row.revision == revision
                and row.expires_at > await database_now(session)
            ):
                row.focus = target.fields()
                row.clarification = clarification

    async def anchor(self, scope: Scope, message_id: int) -> ConversationViewRow | None:
        async with self._session() as session:
            return (
                await session.scalars(
                    select(ConversationViewRow).where(
                        ConversationViewRow.actor_id == scope.actor,
                        ConversationViewRow.chat_id == scope.chat,
                        ConversationViewRow.bot_id == scope.bot,
                        ConversationViewRow.message_id == message_id,
                        ConversationViewRow.expires_at > await database_now(session),
                    )
                )
            ).one_or_none()

    async def lists(self, scope: Scope) -> list[ConversationViewRow]:
        async with self._session() as session:
            return list(
                (
                    await session.scalars(
                        select(ConversationViewRow)
                        .where(
                            ConversationViewRow.actor_id == scope.actor,
                            ConversationViewRow.chat_id == scope.chat,
                            ConversationViewRow.bot_id == scope.bot,
                            ConversationViewRow.message_id.is_not(None),
                            ConversationViewRow.references[0]["kind"].astext == "email",
                            ConversationViewRow.expires_at
                            > await database_now(session),
                        )
                        .order_by(ConversationViewRow.message_id.desc())
                        .limit(2)
                    )
                ).all()
            )

    async def prepare(self, scope: Scope, view: View, locale: str) -> Presentation:
        async with self._session.begin() as session:
            return prepare_view(
                session, scope, view, locale, await database_now(session)
            )

    async def bind(self, view_id: UUID, scope: Scope, message_id: int) -> None:
        async with self._session.begin() as session:
            await bind_view(session, view_id, scope, message_id)

    async def expire(self) -> None:
        async with self._session.begin() as session:
            now = await database_now(session)
            stale_views = (
                select(ConversationViewRow.id)
                .where(ConversationViewRow.expires_at <= now)
                .order_by(ConversationViewRow.expires_at)
                .limit(100)
                .with_for_update(skip_locked=True)
            )
            await session.execute(
                delete(ConversationViewRow).where(
                    ConversationViewRow.id.in_(stale_views)
                )
            )
            key = (
                ConversationContextRow.actor_id,
                ConversationContextRow.chat_id,
                ConversationContextRow.bot_id,
            )
            stale_context = (
                select(*key)
                .where(ConversationContextRow.expires_at <= now)
                .order_by(ConversationContextRow.expires_at)
                .limit(100)
                .with_for_update(skip_locked=True)
            )
            await session.execute(
                delete(ConversationContextRow).where(tuple_(*key).in_(stale_context))
            )
