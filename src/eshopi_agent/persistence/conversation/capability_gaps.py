"""Store scoped gap observations and read grouped counts for the Bot."""

from datetime import datetime
from hashlib import sha256
from typing import Literal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    String,
    and_,
    func,
    select,
    type_coerce,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import ColumnElement

from eshopi_agent.persistence.base import Base
from eshopi_agent.persistence.database import PostgresStore, database_now
from eshopi_agent.shared.capability_gaps import GAP_DESCRIPTIONS, gap_description
from eshopi_agent.shared.conversation_views import Scope

type GapWrite = Literal["saved", "pending", "rejected", "duplicate", "unverified"]


class GapCategoryRow(Base):
    __tablename__ = "capability_gap_categories"
    __table_args__ = (
        CheckConstraint(
            "state IN ('pending', 'approved', 'rejected')", name="ck_gap_review_state"
        ),
        CheckConstraint(
            "(state = 'approved') = (canonical_id IS NOT NULL)",
            name="ck_gap_review_target",
        ),
    )
    actor_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    bot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    capability_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    state: Mapped[str] = mapped_column(String(10), server_default="pending")
    canonical_id: Mapped[str | None] = mapped_column(String(64))
    reviewed_by: Mapped[str | None] = mapped_column(String)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CapabilityGapObservationRow(Base):
    __tablename__ = "capability_gap_observations"
    __table_args__ = (
        CheckConstraint(
            "(candidate_id IS NULL AND capability_id IN ('email.auto_reply', 'allegro.stock_sync')) "
            "OR (candidate_id IS NOT NULL AND candidate_id = capability_id)",
            name="ck_gap_review_reference",
        ),
        ForeignKeyConstraint(
            ["actor_id", "chat_id", "bot_id", "candidate_id"],
            [
                "capability_gap_categories.actor_id",
                "capability_gap_categories.chat_id",
                "capability_gap_categories.bot_id",
                "capability_gap_categories.capability_id",
            ],
            name="fk_gap_candidate",
        ),
        CheckConstraint(
            "actor_id > 0 AND chat_id > 0 AND bot_id > 0", name="ck_gap_scope_positive"
        ),
        CheckConstraint(
            "request_digest ~ '^[0-9a-f]{64}$'", name="ck_gap_request_digest"
        ),
        CheckConstraint(
            r"capability_id ~ '^[a-z][a-z0-9_]*([.][a-z][a-z0-9_]*)+$'",
            name="ck_gap_capability_id",
        ),
        CheckConstraint(
            "char_length(capability_description) > 0", name="ck_gap_description"
        ),
    )

    actor_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    bot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    request_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    capability_id: Mapped[str] = mapped_column(String(64))
    capability_description: Mapped[str] = mapped_column(String(120))
    candidate_id: Mapped[str | None] = mapped_column(String(64))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PostgresCapabilityGaps(PostgresStore):
    async def record(
        self, scope: Scope, delivery_key: str, capability_id: str, description: str
    ) -> GapWrite:
        if gap_description(capability_id) != description:
            raise ValueError("Unreviewed capability gap")
        try:
            async with self._session.begin() as session:
                candidate_id = None
                review_state = "approved"
                if capability_id not in GAP_DESCRIPTIONS:
                    candidate_id = capability_id
                    await session.execute(
                        insert(GapCategoryRow)
                        .values(
                            actor_id=scope.actor,
                            chat_id=scope.chat,
                            bot_id=scope.bot,
                            capability_id=candidate_id,
                        )
                        .on_conflict_do_nothing()
                    )
                    review_state = (
                        await session.execute(
                            select(GapCategoryRow.state).where(
                                *self._category_scope(scope),
                                GapCategoryRow.capability_id == candidate_id,
                            )
                        )
                    ).scalar_one()
                inserted = await session.scalar(
                    insert(CapabilityGapObservationRow)
                    .values(
                        actor_id=scope.actor,
                        chat_id=scope.chat,
                        bot_id=scope.bot,
                        request_digest=sha256(delivery_key.encode()).hexdigest(),
                        capability_id=capability_id,
                        capability_description=description,
                        candidate_id=candidate_id,
                        recorded_at=await database_now(session),
                    )
                    .on_conflict_do_nothing(
                        index_elements=(
                            "actor_id",
                            "chat_id",
                            "bot_id",
                            "request_digest",
                        )
                    )
                    .returning(CapabilityGapObservationRow.request_digest)
                )
                if inserted is None:
                    # Roll back a candidate created by a differently classified replay.
                    await session.rollback()
                    return "duplicate"
            if review_state == "pending":
                return "pending"
            if review_state == "rejected":
                return "rejected"
            return "saved"
        except SQLAlchemyError:
            return "unverified"

    @staticmethod
    def _category_scope(scope: Scope) -> tuple[ColumnElement[bool], ...]:
        return (
            GapCategoryRow.actor_id == scope.actor,
            GapCategoryRow.chat_id == scope.chat,
            GapCategoryRow.bot_id == scope.bot,
        )

    async def list_categories(
        self, scope: Scope
    ) -> tuple[tuple[str, str, str | None, int], ...]:
        category = GapCategoryRow
        observation = CapabilityGapObservationRow
        statement = (
            select(
                category.capability_id,
                category.state,
                category.canonical_id,
                func.count(),
            )
            .join(observation)
            .where(*self._category_scope(scope))
            .group_by(
                category.actor_id,
                category.chat_id,
                category.bot_id,
                category.capability_id,
            )
            .order_by(category.capability_id)
        )
        async with self._session() as session:
            return tuple(
                (key, state, target, count)
                for key, state, target, count in (
                    await session.execute(statement)
                ).tuples()
            )

    async def review_category(
        self,
        scope: Scope,
        category_id: str,
        decision: Literal["approve", "reject", "merge"],
        target: str | None = None,
    ) -> None:
        if decision not in ("approve", "reject", "merge") or (decision == "merge") != (
            target is not None
        ):
            raise ValueError("Invalid review decision")
        if not gap_description(category_id) or target == category_id:
            raise ValueError("Invalid category")
        canonical = category_id if decision == "approve" else target
        state = "approved" if canonical is not None else "rejected"
        async with self._session.begin() as session:
            # Final decisions are immutable, so an approved merge target needs no write lock.
            if target is not None and target not in GAP_DESCRIPTIONS:
                approved = await session.scalar(
                    select(GapCategoryRow.canonical_id).where(
                        *self._category_scope(scope),
                        GapCategoryRow.capability_id == target,
                        GapCategoryRow.state == "approved",
                    )
                )
                if approved != target or not gap_description(target):
                    raise ValueError(
                        "Merge target must be an approved canonical category"
                    )
            category = await session.scalar(
                select(GapCategoryRow)
                .where(
                    *self._category_scope(scope),
                    GapCategoryRow.capability_id == category_id,
                )
                .with_for_update()
            )
            if category is None:
                raise ValueError("Unknown category in scope")
            if category.state != "pending":
                if category.state == state and category.canonical_id == canonical:
                    return
                raise ValueError("Category already has a different decision")
            category.state = state
            category.canonical_id = canonical
            category.reviewed_by = await session.scalar(select(func.current_user()))
            category.reviewed_at = await database_now(session)

    async def counts(self, scope: Scope) -> tuple[tuple[str, int], ...] | None:
        observation = CapabilityGapObservationRow
        count = func.count()
        category = GapCategoryRow
        canonical = type_coerce(
            func.coalesce(category.canonical_id, observation.capability_id), String
        )
        statement = (
            select(canonical, count)
            .select_from(observation)
            .outerjoin(
                category,
                and_(
                    category.actor_id == observation.actor_id,
                    category.chat_id == observation.chat_id,
                    category.bot_id == observation.bot_id,
                    category.capability_id == observation.candidate_id,
                ),
            )
            .where(
                (observation.candidate_id.is_(None) | (category.state == "approved")),
                observation.actor_id == scope.actor,
                observation.chat_id == scope.chat,
                observation.bot_id == scope.bot,
            )
            .group_by(canonical)
            .order_by(count.desc(), canonical)
        )
        try:
            async with self._session() as session:
                rows = (await session.execute(statement)).tuples()
                return tuple(
                    (capability_id, occurrences) for capability_id, occurrences in rows
                )
        except SQLAlchemyError:
            return None
