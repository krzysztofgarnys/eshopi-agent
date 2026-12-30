"""Atomic, owner-scoped task changes in PostgreSQL."""

from collections.abc import Awaitable, Callable
from dataclasses import replace
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, exists, func, select, true, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only
from sqlalchemy.sql.elements import ColumnElement

from eshopi_agent.persistence.database import PostgresStore, database_now
from eshopi_agent.persistence.email.account_models import (
    EmailAccountRow,
    lock_email_account,
)
from eshopi_agent.persistence.email.monitoring_models import (
    MailBatchRow,
    MailboxSyncRow,
    RecoveryEpisodeRow,
)
from eshopi_agent.persistence.tasks.models import (
    GrantRow,
    OccurrenceRow,
    ReceiptRow,
    TaskRow,
)
from eshopi_agent.persistence.tasks.run_state import stage_missed_local_time_gap
from eshopi_agent.shared.scheduling import InvalidSchedule, first_slot
from eshopi_agent.shared.tasks import (
    CLASSIFY_AND_NOTIFY,
    EMAIL_MONITOR,
    READ_AND_NOTIFY,
    REMINDER,
    Change,
    Definition,
    DeliveryState,
    EmailAccountListing,
    EmailAccountView,
    EmailMonitorView,
    EmailTarget,
    Outcome,
    OutcomeKind,
    ReminderScope,
    State,
    StoreUnavailable,
    Task,
)
from eshopi_agent.workflows.schedule import WORKFLOW

LIST_BATCH_SIZE = 50
ACCOUNT_METADATA = load_only(
    EmailAccountRow.id,
    EmailAccountRow.alias,
    EmailAccountRow.enabled,
    EmailAccountRow.authorization_generation,
    raiseload=True,
)


def _delivery(grant: GrantRow | None) -> DeliveryState:
    if grant is None:
        return DeliveryState.UNAUTHORIZED
    return DeliveryState.HELD if grant.held_at is not None else DeliveryState.AUTHORIZED


def _task_view(
    task: TaskRow,
    grant: GrantRow | None,
    account: EmailAccountRow | None,
    sync: MailboxSyncRow | None,
    classification_blocked: bool = False,
) -> Task:
    delivery = _delivery(grant)
    reason = grant.hold_reason if grant is not None else None
    if reason is None and classification_blocked:
        reason = "classification_configuration"
    email = None
    if account is not None:
        reset = sync.observed_uidvalidity if sync is not None else None
        email = account.target(reset)
        if not account.enabled or (
            grant is not None
            and grant.account_generation != account.authorization_generation
        ):
            delivery = DeliveryState.HELD
            reason = "email_account_revoked"
    return replace(
        task.definition(delivery, email, reason),
        grant_id=grant.id if grant is not None and email is not None else None,
        classification=grant is not None and grant.action == CLASSIFY_AND_NOTIFY,
    )


def _monitor_view(
    task: TaskRow,
    grant: GrantRow | None,
    enabled: bool,
    generation: int,
    scope: ReminderScope,
) -> EmailMonitorView:
    stale = grant is not None and grant.account_generation != generation
    valid = (
        grant is not None
        and (grant.actor_id, grant.bot_id, grant.chat_id)
        == (scope.actor, scope.bot, scope.chat)
        and grant.email_account_id == task.email_account_id
        and grant.action in (READ_AND_NOTIFY, CLASSIFY_AND_NOTIFY)
    )
    delivery = (
        _delivery(grant)
        if valid and enabled and not stale and task.state == State.ENABLED
        else DeliveryState.UNAUTHORIZED
    )
    return EmailMonitorView(
        task.name,
        task.schedule(),
        State(task.state),
        valid and grant is not None and grant.action == CLASSIFY_AND_NOTIFY,
        delivery,
        stale,
    )


class PostgresTaskStore(PostgresStore):
    async def email_account(self, alias: str) -> EmailTarget | None:
        try:
            async with self._session() as session:
                row = await session.scalar(
                    select(EmailAccountRow)
                    .options(ACCOUNT_METADATA)
                    .where(
                        EmailAccountRow.alias == alias.strip().lower(),
                        EmailAccountRow.enabled.is_(True),
                    )
                )
                return row.target() if row is not None else None
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def has_receipt(self, key: str) -> bool:
        try:
            async with self._session() as session:
                return await session.get(ReceiptRow, key) is not None
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def monitoring_counts(
        self, scope: ReminderScope
    ) -> dict[str, dict[str, int]]:
        if not _scope_allowed(scope, scope.actor) or scope.chat != scope.actor:
            raise StoreUnavailable
        accounts = (
            select(
                func.count().filter(EmailAccountRow.enabled.is_(True)).label("enabled"),
                func.count()
                .filter(EmailAccountRow.enabled.is_(False))
                .label("disabled"),
            )
            .select_from(EmailAccountRow)
            .subquery()
        )
        active = and_(
            TaskRow.state == State.ENABLED,
            EmailAccountRow.enabled.is_(True),
            GrantRow.held_at.is_(None),
            GrantRow.account_generation == EmailAccountRow.authorization_generation,
        )
        monitors = (
            select(
                func.count().filter(active).label("active"),
                func.count().filter(TaskRow.state == State.PAUSED).label("paused"),
            )
            .select_from(EmailAccountRow)
            .join(TaskRow, _inventory_monitor_match(scope))
            .join(GrantRow, GrantRow.task_id == TaskRow.id)
            .where(
                GrantRow.actor_id == scope.actor,
                GrantRow.chat_id == scope.chat,
                GrantRow.bot_id == scope.bot,
                GrantRow.email_account_id == EmailAccountRow.id,
                GrantRow.action.in_((READ_AND_NOTIFY, CLASSIFY_AND_NOTIFY)),
            )
            .subquery()
        )
        try:
            async with self._session() as session:
                row = (
                    await session.execute(
                        select(
                            accounts.c.enabled,
                            accounts.c.disabled,
                            monitors.c.active,
                            monitors.c.paused,
                        ).select_from(accounts.join(monitors, true()))
                    )
                ).one()
        except SQLAlchemyError:
            raise StoreUnavailable from None
        return {
            "Email accounts": {"enabled": row.enabled, "disabled": row.disabled},
            "Inbox monitors": {"active": row.active, "paused": row.paused},
        }

    async def list_email_accounts(self, scope: ReminderScope) -> EmailAccountListing:
        statement = (
            select(
                EmailAccountRow.alias,
                EmailAccountRow.host,
                EmailAccountRow.port,
                EmailAccountRow.enabled,
                EmailAccountRow.authorization_generation,
                TaskRow,
                GrantRow,
            )
            .outerjoin(TaskRow, _inventory_monitor_match(scope))
            .outerjoin(GrantRow, GrantRow.task_id == TaskRow.id)
            .order_by(EmailAccountRow.alias, TaskRow.name, TaskRow.id)
            .execution_options(yield_per=LIST_BATCH_SIZE)
        )
        accounts: dict[str, tuple[str, int, bool, list[EmailMonitorView]]] = {}
        try:
            async with self._session() as session:
                rows = await session.stream(statement)
                try:
                    async for (
                        alias,
                        host,
                        port,
                        enabled,
                        generation,
                        task,
                        grant,
                    ) in rows:
                        _, _, _, monitors = accounts.setdefault(
                            alias, (host, port, enabled, [])
                        )
                        if task is not None:
                            monitors.append(
                                _monitor_view(task, grant, enabled, generation, scope)
                            )
                finally:
                    await rows.close()
        except SQLAlchemyError:
            raise StoreUnavailable from None
        return EmailAccountListing(
            tuple(
                EmailAccountView(alias, host, port, enabled, tuple(monitors))
                for alias, (host, port, enabled, monitors) in accounts.items()
            )
        )

    async def list(self, owner: int) -> tuple[Task, ...]:
        stopped = exists().where(
            RecoveryEpisodeRow.task_id == TaskRow.id,
            RecoveryEpisodeRow.grant_id == GrantRow.id,
            RecoveryEpisodeRow.operation == "classification",
            RecoveryEpisodeRow.state == "stopped",
            RecoveryEpisodeRow.safe_reason == "classification_configuration",
        )
        statement = (
            select(TaskRow, GrantRow, EmailAccountRow, MailboxSyncRow, stopped)
            .options(ACCOUNT_METADATA)
            .outerjoin(GrantRow, GrantRow.task_id == TaskRow.id)
            .outerjoin(EmailAccountRow, EmailAccountRow.id == TaskRow.email_account_id)
            .outerjoin(MailboxSyncRow, MailboxSyncRow.task_id == TaskRow.id)
            .where(TaskRow.owner_id == owner, TaskRow.task_type != WORKFLOW)
            .order_by(TaskRow.id)
            .execution_options(yield_per=LIST_BATCH_SIZE)
        )
        try:
            tasks: list[Task] = []
            async with self._session() as session:
                rows = await session.stream(statement)
                try:
                    async for task, grant, account, sync, blocked in rows:
                        tasks.append(_task_view(task, grant, account, sync, blocked))
                finally:
                    await rows.close()
            return tuple(tasks)
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def resolve(
        self, owner: int, selector: UUID | str
    ) -> Task | tuple[Task, ...] | Outcome:
        statement = (
            select(TaskRow, GrantRow, EmailAccountRow, MailboxSyncRow)
            .options(ACCOUNT_METADATA)
            .outerjoin(GrantRow, GrantRow.task_id == TaskRow.id)
            .outerjoin(EmailAccountRow, EmailAccountRow.id == TaskRow.email_account_id)
            .outerjoin(MailboxSyncRow, MailboxSyncRow.task_id == TaskRow.id)
            .where(TaskRow.owner_id == owner, TaskRow.task_type != WORKFLOW)
        )
        try:
            async with self._session() as session:
                if isinstance(selector, UUID):
                    row = (
                        await session.execute(statement.where(TaskRow.id == selector))
                    ).one_or_none()
                    return (
                        _task_view(*row)
                        if row is not None
                        else Outcome(OutcomeKind.MISSING)
                    )
                matches: list[Task] = []
                name = selector.casefold()
                rows = await session.stream(
                    statement.order_by(TaskRow.id).execution_options(
                        yield_per=LIST_BATCH_SIZE
                    )
                )
                try:
                    async for row, grant, account, sync in rows:
                        if row.name.casefold() == name:
                            matches.append(_task_view(row, grant, account, sync))
                finally:
                    await rows.close()
                if len(matches) > 1:
                    return tuple(matches)
                return matches[0] if matches else Outcome(OutcomeKind.MISSING)
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def create(
        self,
        owner: int,
        key: str,
        definition: Definition,
        *,
        scope: ReminderScope | None = None,
    ) -> Outcome:
        if scope is not None and not _scope_allowed(scope, owner):
            return Outcome(OutcomeKind.UNAVAILABLE)
        email = definition.email
        if email != (scope.email if scope is not None else None):
            return Outcome(OutcomeKind.SCOPE_CHANGED)

        async def change(session: AsyncSession) -> Outcome:
            if email is not None:
                denial = await _email_activation(session, email, None)
                if denial is not None:
                    return Outcome(denial)
            task_id = uuid4()
            schedule = definition.schedule
            row = TaskRow(
                id=task_id,
                owner_id=owner,
                task_type=EMAIL_MONITOR if email is not None else REMINDER,
                email_account_id=email.id if email is not None else None,
                name=definition.name,
                reminder_text=definition.reminder_text if email is None else None,
                frequency=schedule.frequency,
                interval_minutes=schedule.interval_minutes,
                weekday=schedule.weekday,
                local_time=schedule.local_time,
                time_zone=schedule.time_zone,
                state=State.ENABLED,
            )
            session.add(row)
            if scope is not None:
                # The grant's foreign key requires the definition to exist in this transaction.
                await session.flush()
                await _enable_delivery(session, row, scope, None)
            delivery = DeliveryState.AUTHORIZED if scope else DeliveryState.UNAUTHORIZED
            return Outcome(OutcomeKind.CREATED, task_id, State.ENABLED, delivery)

        return await self._apply_confirmed_change_once(key, change)

    async def change(
        self,
        owner: int,
        key: str,
        target: UUID,
        change: Change,
        *,
        scope: ReminderScope | None = None,
    ) -> Outcome:
        if scope is not None and (
            change != Change.RESUME or not _scope_allowed(scope, owner)
        ):
            return Outcome(OutcomeKind.UNAVAILABLE)

        async def apply(session: AsyncSession) -> Outcome:
            row = await session.scalar(
                select(TaskRow)
                .where(
                    TaskRow.owner_id == owner,
                    TaskRow.id == target,
                    TaskRow.task_type != WORKFLOW,
                )
                .with_for_update()
            )
            if row is None:
                return Outcome(OutcomeKind.MISSING)
            grant = await session.get(GrantRow, target, with_for_update=True)
            state = change.state()
            if row.email_account_id is not None:
                if change == Change.RESUME:
                    if (
                        scope is None
                        or scope.email is None
                        or scope.email.id != row.email_account_id
                    ):
                        return Outcome(OutcomeKind.SCOPE_CHANGED)
                    denial = await _email_activation(session, scope.email, row.id)
                    if denial is not None:
                        return Outcome(denial)
                    sync = await session.get(
                        MailboxSyncRow, row.id, with_for_update=True
                    )
                    expected = sync.observed_uidvalidity if sync is not None else None
                    if scope.email.reset_uidvalidity != expected:
                        return Outcome(OutcomeKind.SCOPE_CHANGED)
                    if sync is not None and expected is not None:
                        sync.reset_uidvalidity = expected
                        sync.revision += 1
                        await _cancel_email_batch(session, row.id)
                else:
                    await lock_email_account(session, row.email_account_id)
            elif scope is not None and scope.email is not None:
                return Outcome(OutcomeKind.SCOPE_CHANGED)
            if change != Change.RESUME:
                await _cancel_pending(session, row)
                if grant is not None:
                    await session.delete(grant)
                    await session.flush()
            if state is None:
                if row.email_account_id is not None:
                    await _cancel_email_batch(session, target)
                await session.execute(
                    delete(TaskRow).where(
                        TaskRow.id == target,
                        TaskRow.owner_id == owner,
                        TaskRow.task_type != WORKFLOW,
                    )
                )
                return Outcome(OutcomeKind.DELETED, target)
            if scope is not None and (
                row.state != State.ENABLED
                or grant is None
                or grant.held_at is not None
                or (grant.actor_id, grant.bot_id, grant.chat_id)
                != (scope.actor, scope.bot, scope.chat)
                or (
                    scope.email is not None
                    and (
                        grant.account_generation != scope.email.generation
                        or grant.action == CLASSIFY_AND_NOTIFY
                    )
                )
            ):
                await _cancel_pending(session, row)
                if grant is not None and grant.action == CLASSIFY_AND_NOTIFY:
                    await _cancel_email_batch(session, row.id)
                await _enable_delivery(session, row, scope, grant)
                row.state = state
                return Outcome(
                    OutcomeKind.UPDATED, target, state, DeliveryState.AUTHORIZED
                )
            delivery = (
                _delivery(grant)
                if change == Change.RESUME
                else DeliveryState.UNAUTHORIZED
            )
            if row.state == state:
                return Outcome(OutcomeKind.ALREADY_IN_STATE, target, state, delivery)
            row.state = state
            return Outcome(OutcomeKind.UPDATED, target, state, delivery)

        return await self._apply_confirmed_change_once(key, apply)

    async def set_classification(
        self,
        owner: int,
        key: str,
        target: UUID,
        grant_id: UUID,
        enabled: bool,
        scope: ReminderScope,
    ) -> Outcome:
        email = scope.email
        if email is None or not _scope_allowed(scope, owner):
            return Outcome(OutcomeKind.SCOPE_CHANGED)

        async def change(session: AsyncSession) -> Outcome:
            task = await session.scalar(
                select(TaskRow)
                .where(
                    TaskRow.owner_id == owner,
                    TaskRow.id == target,
                    TaskRow.task_type != WORKFLOW,
                )
                .with_for_update()
            )
            if task is None:
                return Outcome(OutcomeKind.MISSING)
            grant = await session.get(GrantRow, target, with_for_update=True)
            if (
                task.email_account_id != email.id
                or task.state != State.ENABLED
                or grant is None
                or grant.id != grant_id
                or (grant.actor_id, grant.bot_id, grant.chat_id)
                != (scope.actor, scope.bot, scope.chat)
                or grant.account_generation != email.generation
                or grant.action not in (READ_AND_NOTIFY, CLASSIFY_AND_NOTIFY)
                or (enabled and grant.held_at is not None)
            ):
                return Outcome(OutcomeKind.SCOPE_CHANGED)
            account = await lock_email_account(session, email.id)
            if (
                account is None
                or not account.enabled
                or (account.alias, account.authorization_generation)
                != (email.alias, email.generation)
            ):
                return Outcome(OutcomeKind.SCOPE_CHANGED)
            if enabled == (grant.action == CLASSIFY_AND_NOTIFY):
                return Outcome(
                    OutcomeKind.ALREADY_IN_STATE,
                    target,
                    State.ENABLED,
                    _delivery(grant),
                )
            outstanding = await session.scalar(
                select(
                    exists().where(
                        MailBatchRow.task_id == target,
                        MailBatchRow.status.in_(("pending", "dispatching")),
                    )
                )
            )
            if enabled and outstanding:
                return Outcome(OutcomeKind.CONFLICT)
            await _cancel_pending(session, task)
            if not enabled:
                await _cancel_email_batch(session, target)
            if grant.held_at is not None:
                # A scope reduction cannot clear an unresolved delivery or inbox hold.
                grant.id = uuid4()
                grant.action = READ_AND_NOTIFY
                return Outcome(
                    OutcomeKind.UPDATED, target, State.ENABLED, DeliveryState.HELD
                )
            await _enable_delivery(session, task, scope, grant)
            if enabled:
                grant.action = CLASSIFY_AND_NOTIFY
            return Outcome(
                OutcomeKind.UPDATED, target, State.ENABLED, DeliveryState.AUTHORIZED
            )

        return await self._apply_confirmed_change_once(key, change)

    async def _apply_confirmed_change_once(
        self, key: str, change: Callable[[AsyncSession], Awaitable[Outcome]]
    ) -> Outcome:
        commit_attempted = False
        try:
            async with self._session() as session:
                claimed = await session.scalar(
                    insert(ReceiptRow)
                    .values(delivery_key=key)
                    .on_conflict_do_nothing(index_elements=[ReceiptRow.delivery_key])
                    .returning(ReceiptRow.delivery_key)
                )
                if claimed is None:
                    return Outcome(OutcomeKind.ALREADY_PROCESSED)
                outcome = await change(session)
                if outcome.kind in (
                    OutcomeKind.MISSING,
                    OutcomeKind.CONFLICT,
                    OutcomeKind.SCOPE_CHANGED,
                ):
                    return outcome
                await session.flush()
                commit_attempted = True
                await session.commit()
                return outcome
        except (SQLAlchemyError, InvalidSchedule):
            if commit_attempted:
                # The server may have committed even if the driver saw an error.
                return await self._verify_mutation_receipt_after_commit_error(key)
            return Outcome(OutcomeKind.UNAVAILABLE)

    async def _verify_mutation_receipt_after_commit_error(self, key: str) -> Outcome:
        try:
            if await self.has_receipt(key):
                return Outcome(OutcomeKind.ALREADY_PROCESSED)
        except StoreUnavailable:
            pass
        return Outcome(OutcomeKind.UNCERTAIN)


def _inventory_monitor_match(scope: ReminderScope) -> ColumnElement[bool]:
    return and_(
        TaskRow.email_account_id == EmailAccountRow.id,
        TaskRow.owner_id == scope.actor,
        TaskRow.task_type == EMAIL_MONITOR,
    )


def _scope_allowed(scope: ReminderScope, owner: int) -> bool:
    return scope.actor == owner and all(
        type(value) is int and 0 < value <= 2**63 - 1
        for value in (scope.actor, scope.bot, scope.chat)
    )


async def _email_activation(
    session: AsyncSession, target: EmailTarget, current: UUID | None
) -> OutcomeKind | None:
    account = await lock_email_account(session, target.id)
    if (
        account is None
        or not account.enabled
        or account.authorization_generation != target.generation
        or account.alias != target.alias
        or (current is None and target.reset_uidvalidity is not None)
    ):
        return OutcomeKind.SCOPE_CHANGED
    if await session.scalar(
        select(
            exists().where(
                TaskRow.email_account_id == target.id,
                TaskRow.state == State.ENABLED,
                TaskRow.id != current,
            )
        )
    ) or await session.scalar(
        select(
            exists().where(
                MailBatchRow.account_id == target.id,
                MailBatchRow.status == "dispatching",
            )
        )
    ):
        return OutcomeKind.CONFLICT
    return None


async def _cancel_email_batch(session: AsyncSession, task_id: UUID) -> None:
    await session.execute(
        update(MailBatchRow)
        .where(MailBatchRow.task_id == task_id, MailBatchRow.status == "pending")
        .values(
            status="canceled",
            pending_uids=None,
            ready_at=None,
            reason="grant_revoked",
            updated_at=func.clock_timestamp(),
        )
    )


async def _enable_delivery(
    session: AsyncSession,
    task: TaskRow,
    scope: ReminderScope,
    existing: GrantRow | None,
) -> None:
    now = await database_now(session)
    result = first_slot(task.schedule(), now)
    grant = existing if existing is not None else GrantRow(task_id=task.id)
    grant.id = uuid4()
    grant.actor_id = scope.actor
    grant.bot_id = scope.bot
    grant.chat_id = scope.chat
    grant.action = READ_AND_NOTIFY if scope.email is not None else "send_reminder"
    grant.email_account_id = scope.email.id if scope.email is not None else None
    grant.account_generation = (
        scope.email.generation if scope.email is not None else None
    )
    grant.authorized_at = now
    grant.held_at = None
    grant.hold_reason = None
    if existing is None:
        session.add(grant)
    task.next_due_at = result.next_due
    if result.gap is not None:
        stage_missed_local_time_gap(session, task, grant, result.gap, now)


async def _cancel_pending(session: AsyncSession, task: TaskRow) -> None:
    task.next_due_at = None
    await session.execute(
        update(OccurrenceRow)
        .where(
            OccurrenceRow.task_id == task.id,
            OccurrenceRow.status.in_(("ready", "claimed", "retry_wait")),
        )
        .values(
            status="canceled",
            reason="grant_revoked",
            claim_token=None,
            claim_until=None,
            ready_at=None,
            updated_at=func.clock_timestamp(),
        )
    )
