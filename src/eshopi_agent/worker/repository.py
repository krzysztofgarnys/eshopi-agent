"""PostgreSQL occurrence coordination. Network calls stay outside transactions."""

import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from eshopi_agent.persistence.prompts.versions import selected_prompt
from eshopi_agent.shared.database import PostgresStore, database_now
from eshopi_agent.shared.rows import (
    AttemptRow,
    EmailAccountRow,
    EmailClassificationRow,
    GrantRow,
    LockedEmailAccount,
    MailBatchRow,
    MailboxSyncRow,
    MissedRow,
    OccurrenceRow,
    RecoveryEpisodeRow,
    TaskRow,
    lock_email_account,
    record_local_gap,
)
from eshopi_agent.shared.scheduling import InvalidSchedule, due_slots
from eshopi_agent.shared.tasks import (
    CLASSIFY_AND_NOTIFY,
    EMAIL_MONITOR,
    ReminderScope,
    State,
    StoreUnavailable,
)
from eshopi_agent.worker import email_recovery_repository as recovery
from eshopi_agent.worker import email_repository, email_work_repository
from eshopi_agent.worker.credential_crypto import CredentialCipher
from eshopi_agent.worker.email_classification import Reason as ClassificationReason
from eshopi_agent.worker.email_classification import Result, Work
from eshopi_agent.worker.email_imap import FailureKind, MailboxSnapshot
from eshopi_agent.worker.email_repository import ReadPermit
from eshopi_agent.worker.execution import (
    OWNERSHIP_SECONDS,
    RETRY_WINDOW,
    Claim,
    DeliveryResult,
    Dispatch,
    Reason,
    ResultKind,
    WorkerIdentity,
    next_retry,
)
from eshopi_agent.worker.run_state import hold as _hold
from eshopi_agent.worker.run_state import transition as _transition

LOG = logging.getLogger(__name__)
PAGE_LIMIT = 16
OPEN = ("ready", "claimed", "dispatching", "retry_wait")
LEASE = timedelta(seconds=OWNERSHIP_SECONDS)


def _audit(row: OccurrenceRow, action: str, result: str) -> None:
    LOG.info(
        "actor=%s task=%s occurrence=%s operation=%s result=%s",
        row.actor_id,
        row.task_id,
        row.id,
        action,
        result,
    )


class PostgresScheduledStore(PostgresStore):
    def __init__(
        self,
        url: URL,
        cipher: CredentialCipher | None = None,
        *,
        classification_enabled: bool = False,
    ) -> None:
        super().__init__(url)
        self._credential_cipher = cipher
        self._classification_enabled = classification_enabled

    async def materialize(self, identity: WorkerIdentity) -> int:
        is_open = exists(
            select(OccurrenceRow.id)
            .where(
                OccurrenceRow.task_id == TaskRow.id,
                OccurrenceRow.status.in_(OPEN),
            )
            .correlate(TaskRow)
        )
        statement = (
            select(TaskRow)
            .options(
                load_only(
                    TaskRow.id,
                    TaskRow.owner_id,
                    TaskRow.task_type,
                    TaskRow.next_due_at,
                    TaskRow.frequency,
                    TaskRow.interval_minutes,
                    TaskRow.weekday,
                    TaskRow.local_time,
                    TaskRow.time_zone,
                    raiseload=True,
                )
            )
            .join(GrantRow, GrantRow.task_id == TaskRow.id)
            .where(
                TaskRow.owner_id == identity.actor,
                TaskRow.state == State.ENABLED,
                TaskRow.next_due_at <= func.clock_timestamp(),
                GrantRow.held_at.is_(None),
                ~is_open,
                or_(
                    TaskRow.task_type != EMAIL_MONITOR,
                    exists(
                        select(EmailAccountRow.id).where(
                            EmailAccountRow.id == TaskRow.email_account_id,
                            EmailAccountRow.enabled.is_(True),
                            EmailAccountRow.authorization_generation
                            == GrantRow.account_generation,
                        )
                    ),
                ),
            )
            .order_by(TaskRow.next_due_at, TaskRow.id)
            .limit(PAGE_LIMIT)
            .with_for_update(of=TaskRow, skip_locked=True)
        )
        try:
            async with self._session.begin() as session:
                tasks = (await session.scalars(statement)).all()
                now = await database_now(session)
                for task in tasks:
                    grant = await session.get(GrantRow, task.id, with_for_update=True)
                    if (
                        grant is not None
                        and task.next_due_at is not None
                        and grant.held_at is None
                    ):
                        await self._materialize_one(session, task, grant, now)
                return len(tasks)
        except SQLAlchemyError:
            raise StoreUnavailable from None

    @staticmethod
    async def _materialize_one(
        session: AsyncSession, task: TaskRow, grant: GrantRow, now: datetime
    ) -> None:
        cursor = task.next_due_at
        assert cursor is not None
        if cursor > now:
            return
        try:
            slots = due_slots(task.schedule(), cursor, now)
        except ValueError:
            _hold(task, grant, now, Reason.SCHEDULE_INVALID)
            LOG.warning(
                "actor=%s task=%s operation=materialize result=schedule_invalid",
                task.owner_id,
                task.id,
            )
            return
        cutoff = slots.due if slots.due is not None else now
        if cutoff > cursor:
            session.add(
                MissedRow(
                    id=uuid4(),
                    task_id=task.id,
                    task_type=task.task_type,
                    grant_id=grant.id,
                    kind="overdue",
                    first_due_at=cursor,
                    cutoff_at=cutoff,
                    recorded_at=now,
                )
            )
        if slots.gap is not None:
            record_local_gap(session, task, grant, slots.gap, now)
        if slots.due is not None:
            await session.execute(
                insert(OccurrenceRow)
                .values(
                    id=uuid4(),
                    task_id=task.id,
                    task_type=task.task_type,
                    grant_id=grant.id,
                    actor_id=task.owner_id,
                    due_at=slots.due,
                    status="ready",
                    ready_at=now,
                    updated_at=now,
                )
                .on_conflict_do_nothing(
                    index_elements=[OccurrenceRow.task_id, OccurrenceRow.due_at]
                )
            )
        task.next_due_at = slots.next_due

    async def claim(self, identity: WorkerIdentity) -> Claim | None:
        statement = (
            select(OccurrenceRow)
            .where(
                OccurrenceRow.actor_id == identity.actor,
                or_(
                    and_(
                        OccurrenceRow.status.in_(("ready", "retry_wait")),
                        OccurrenceRow.ready_at <= func.clock_timestamp(),
                    ),
                    and_(
                        OccurrenceRow.status == "claimed",
                        OccurrenceRow.claim_until <= func.clock_timestamp(),
                    ),
                ),
            )
            .order_by(
                func.coalesce(OccurrenceRow.ready_at, OccurrenceRow.claim_until),
                OccurrenceRow.id,
            )
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        try:
            async with self._session.begin() as session:
                row = await session.scalar(statement)
                if row is None:
                    return None
                now = await database_now(session)
                token = uuid4()
                row.status = "claimed"
                row.claim_token = token
                row.claim_until = now + LEASE
                row.ready_at = None
                row.updated_at = now
                return Claim(row.id, row.task_id, row.task_type, row.actor_id, token)
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def prepare_email_read(
        self, claim: Claim, identity: WorkerIdentity
    ) -> ReadPermit | None:
        try:
            async with self._session.begin() as session:
                task, grant, row = await self._lock_run(
                    session, claim.task_id, claim.occurrence_id
                )
                now = await database_now(session)
                if row is None or not self._owns(row, claim, now, "claimed"):
                    return None
                account = await self._account(session, task)
                if not email_repository.authorized(task, grant, account, row, identity):
                    _transition(row, "canceled", now, Reason.SCOPE_DENIED)
                    _audit(row, "email_authorize", Reason.SCOPE_DENIED)
                    return None
                assert task is not None and grant is not None and account is not None
                if (
                    grant.action == CLASSIFY_AND_NOTIFY
                    and not self._classification_enabled
                ):
                    _hold(task, grant, now, "classification_unavailable")
                    _transition(row, "failed", now, "classification_unavailable")
                    return None
                return await email_repository.prepare_read(
                    session, task, account, grant, row, now, self._credential_cipher
                )
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def finish_email_read(
        self,
        claim: Claim,
        identity: WorkerIdentity,
        permit: ReadPermit,
        result: MailboxSnapshot | FailureKind,
    ) -> None:
        try:
            async with self._session.begin() as session:
                task, grant, row = await self._lock_run(
                    session, claim.task_id, claim.occurrence_id
                )
                now = await database_now(session)
                if row is None or not self._owns(row, claim, now, "claimed"):
                    return
                account = await self._account(session, task)
                if not email_repository.authorized(task, grant, account, row, identity):
                    _transition(row, "canceled", now, Reason.SCOPE_DENIED)
                    return
                assert task is not None and grant is not None
                await email_repository.record_read(
                    session, task, grant, row, permit, result, now
                )
        except SQLAlchemyError:
            # Never grant a send based on the in-memory result of an unknown commit.
            # The next permit or recovered claim consults only durable batches.
            raise StoreUnavailable from None

    @asynccontextmanager
    async def _classification_scope(
        self, claim: Claim, identity: WorkerIdentity
    ) -> AsyncIterator[
        tuple[AsyncSession, email_work_repository.ClassificationClaim] | None
    ]:
        if not self._classification_enabled:
            yield None
            return
        try:
            async with self._session.begin() as session:
                detached = claim.task_type == recovery.CLASSIFICATION_CLAIM
                if detached:
                    task = await session.get(
                        TaskRow, claim.task_id, with_for_update=True
                    )
                    grant = await session.get(
                        GrantRow, claim.task_id, with_for_update=True
                    )
                    row = None
                else:
                    task, grant, row = await self._lock_run(
                        session, claim.task_id, claim.occurrence_id
                    )
                account = await self._account(session, task)
                now = await database_now(session)
                if (
                    task is None
                    or grant is None
                    or account is None
                    or (
                        grant.action != CLASSIFY_AND_NOTIFY
                        or grant.actor_id != identity.actor
                        or grant.bot_id != identity.bot
                    )
                ):
                    yield None
                    return
                if not detached and (
                    row is None
                    or not self._owns(row, claim, now, "claimed")
                    or not email_repository.authorized(
                        task, grant, account, row, identity
                    )
                ):
                    yield None
                    return
                episode = await recovery.active(
                    session, task, grant, recovery.CLASSIFICATION, now
                )
                if detached:
                    if (
                        episode is None
                        or episode.id != claim.occurrence_id
                        or episode.claim_token != claim.token
                        or episode.lease_until is None
                        or episode.lease_until <= now
                        or not recovery.matches(episode, task, grant, account)
                    ):
                        yield None
                        return
                    lease = episode.lease_until
                else:
                    if episode is not None or await recovery.classification_stopped(
                        session, task.id, grant.id
                    ):
                        yield None
                        return
                    assert row is not None and row.claim_until is not None
                    lease = row.claim_until
                yield (
                    session,
                    email_work_repository.ClassificationClaim(
                        task, grant, row, episode, now, lease
                    ),
                )
        except SQLAlchemyError:
            raise StoreUnavailable from None

    @staticmethod
    async def _classification_batches(
        session: AsyncSession,
        scope: email_work_repository.ClassificationClaim,
        work: Work | None = None,
    ) -> list[MailBatchRow]:
        task, grant = scope.task, scope.grant
        batches = []
        if scope.occurrence is not None:
            batch = await email_repository.pending_batch(session, task.id)
            if (
                batch is not None
                and batch.status == "pending"
                and batch.classification_grant_id == grant.id
                and batch.account_id == task.email_account_id
                and (work is None or batch.id == work.batch_id)
            ):
                batches.append(batch)
                if work is not None:
                    return batches
        return batches + await email_work_repository.deferred_batches(
            session, task, grant, scope.now, work
        )

    @classmethod
    async def _classification_item(
        cls,
        session: AsyncSession,
        scope: email_work_repository.ClassificationClaim,
        work: Work,
    ) -> tuple[email_work_repository.WorkScope, EmailClassificationRow] | None:
        for batch in await cls._classification_batches(session, scope, work):
            row = scope.occurrence or await session.get(
                OccurrenceRow, batch.originating_occurrence_id
            )
            if row is None:
                continue
            bound = email_work_repository.WorkScope(
                scope.task, scope.grant, row, batch, scope.now, scope.episode
            )
            item = await email_work_repository.work_row(session, bound, work)
            if item is not None:
                return bound, item
        return None

    async def classification_work(
        self, claim: Claim, identity: WorkerIdentity
    ) -> Work | None:
        async with self._classification_scope(claim, identity) as context:
            if context is None:
                return None
            session, scope = context
            for batch in await self._classification_batches(session, scope):
                items = await email_work_repository.work_rows(session, batch)
                item = email_work_repository.find_work(items, claim, scope.now)
                if item is None:
                    continue
                row = scope.occurrence or await session.get(
                    OccurrenceRow, batch.originating_occurrence_id
                )
                if row is None:
                    continue
                endpoint, password = await email_repository.content_connection(
                    session,
                    batch.account_id,
                    row,
                    self._credential_cipher,
                )
                return Work(
                    batch.id,
                    item.uidvalidity,
                    item.uid,
                    endpoint,
                    password,
                    (scope.lease_until - scope.now).total_seconds(),
                )
            return None

    async def begin_classification(
        self, claim: Claim, identity: WorkerIdentity, work: Work
    ) -> str | None:
        async with self._classification_scope(claim, identity) as context:
            if context is None:
                return None
            session, scope = context
            pair = await self._classification_item(session, scope, work)
            if pair is None:
                return None
            bound, item = pair
            prompt = await selected_prompt(
                session, "classification", item.prompt_version_id
            )
            if (
                not email_work_repository.begin(
                    item, claim, scope.now, prompt.id if prompt else None
                )
                or prompt is None
            ):
                return None
            _audit(bound.occurrence, "classification_submit", "permitted")
            return prompt.instructions

    async def finish_classification(
        self,
        claim: Claim,
        identity: WorkerIdentity,
        work: Work,
        result: Result,
        *,
        submitted: bool = False,
        namespace: int | None = None,
    ) -> None:
        async with self._classification_scope(claim, identity) as context:
            if context is None:
                return
            session, scope = context
            pair = await self._classification_item(session, scope, work)
            if pair is None:
                return
            bound, item = pair
            if (item.status, item.attempt_token) != (
                ("submitting", claim.token) if submitted else ("pending", None)
            ):
                return
            if namespace is not None:
                await email_work_repository.namespace_changed(session, bound, namespace)
                if scope.episode is not None:
                    recovery.close(scope.episode, scope.now, "email_namespace")
                _audit(bound.occurrence, "classification_read", "email_namespace")
                return
            due = None
            episode = scope.episode
            if result.reason in {
                ClassificationReason.TEMPORARY,
                ClassificationReason.CONFIGURATION,
            }:
                if episode is None:
                    episode = recovery.make_episode(
                        scope.task,
                        scope.grant,
                        recovery.CLASSIFICATION,
                        scope.now,
                        result.reason,
                    )
                    session.add(episode)
                if result.reason == ClassificationReason.TEMPORARY:
                    due = await recovery.failed(
                        session, episode, scope.now, result.reason, result.retry_after
                    )
                else:
                    episode.last_failed_at = scope.now
                    recovery.close(episode, scope.now, result.reason)
            elif (
                episode is not None
                and submitted
                and result.reason in {None, ClassificationReason.WITHHELD}
            ):
                await recovery.recovered(session, episode, scope.now)
            email_work_repository.finish(
                item, result, scope.now, submitted, recovery_due=due
            )
            _audit(
                bound.occurrence, "classification_result", item.reason or item.status
            )

    async def claim_classification_recovery(
        self, identity: WorkerIdentity
    ) -> Claim | None:
        if not self._classification_enabled:
            return None
        ep = RecoveryEpisodeRow
        try:
            async with self._session.begin() as session:
                now = await database_now(session)
                candidate = (
                    await session.execute(
                        select(ep.id, ep.task_id)
                        .where(
                            ep.actor_id == identity.actor,
                            ep.bot_id == identity.bot,
                            ep.state == "active",
                            ep.operation == recovery.CLASSIFICATION,
                            ep.next_retry_at <= now,
                            or_(ep.lease_until.is_(None), ep.lease_until <= now),
                            recovery.live_scope(),
                            exists(
                                select(MailBatchRow.id)
                                .join(
                                    MailboxSyncRow,
                                    MailboxSyncRow.task_id == MailBatchRow.task_id,
                                )
                                .where(
                                    MailBatchRow.task_id == ep.task_id,
                                    MailBatchRow.account_id == ep.account_id,
                                    MailBatchRow.classification_grant_id == ep.grant_id,
                                    MailBatchRow.uidvalidity
                                    == MailboxSyncRow.uidvalidity,
                                    MailboxSyncRow.reset_uidvalidity.is_(None),
                                    MailBatchRow.status == "delivered",
                                    email_work_repository.has_due_item(now),
                                )
                                .correlate(ep)
                            ),
                        )
                        .order_by(ep.next_retry_at, ep.id)
                        .limit(1)
                    )
                ).one_or_none()
                if candidate is None:
                    return None
                episode_id, task_id = candidate
                task = await session.get(TaskRow, task_id, with_for_update=True)
                grant = await session.get(GrantRow, task_id, with_for_update=True)
                account = await self._account(session, task)
                episode = await session.get(ep, episode_id, with_for_update=True)
                now = await database_now(session)
                if (
                    task is None
                    or grant is None
                    or account is None
                    or episode is None
                    or not recovery.matches(episode, task, grant, account)
                    or episode.state != "active"
                    or episode.next_retry_at is None
                    or episode.next_retry_at > now
                    or (episode.lease_until is not None and episode.lease_until > now)
                ):
                    return None
                token = uuid4()
                episode.claim_token = token
                episode.lease_until = now + LEASE
                episode.retry_count += 1
                return Claim(
                    episode.id,
                    task.id,
                    recovery.CLASSIFICATION_CLAIM,
                    identity.actor,
                    token,
                )
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def release_classification_recovery(self, claim: Claim) -> None:
        try:
            async with self._session.begin() as session:
                row = await session.get(
                    RecoveryEpisodeRow, claim.occurrence_id, with_for_update=True
                )
                if row is not None and row.claim_token == claim.token:
                    row.claim_token = None
                    row.lease_until = None
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def maintain_classifications(self) -> None:
        try:
            async with self._session.begin() as session:
                now = await database_now(session)
                await recovery.maintain(session, now)
                await email_work_repository.maintain(session, now)
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def permit(
        self, claim: Claim, identity: WorkerIdentity, registered: bool
    ) -> Dispatch | None:
        dispatch = None
        commit_attempted = False
        try:
            async with self._session() as session:
                task, grant, row = await self._lock_run(
                    session, claim.task_id, claim.occurrence_id
                )
                now = await database_now(session)
                if not self._owns(row, claim, now, "claimed") or row is None:
                    return None
                dispatch = await self._permit(
                    session, task, grant, row, claim, identity, registered, now
                )
                await session.flush()
                commit_attempted = True
                await session.commit()
                return dispatch
        except SQLAlchemyError:
            if commit_attempted and dispatch is not None:
                return dispatch if await self._verify_intent(dispatch) else None
            raise StoreUnavailable from None

    async def _permit(
        self,
        session: AsyncSession,
        task: TaskRow | None,
        grant: GrantRow | None,
        row: OccurrenceRow,
        claim: Claim,
        identity: WorkerIdentity,
        registered: bool,
        now: datetime,
    ) -> Dispatch | None:
        if row.task_type == EMAIL_MONITOR:
            if not registered:
                _transition(row, "failed", now, Reason.UNSUPPORTED_TYPE)
                return None
            account = await self._account(session, task)
            if not email_repository.authorized(task, grant, account, row, identity):
                _transition(row, "canceled", now, Reason.SCOPE_DENIED)
                _audit(row, "email_authorize", Reason.SCOPE_DENIED)
                return None
            assert task is not None and grant is not None and account is not None
            if grant.action == CLASSIFY_AND_NOTIFY and not self._classification_enabled:
                _hold(task, grant, now, "classification_unavailable")
                _transition(row, "failed", now, "classification_unavailable")
                return None
            dispatch = await email_repository.permit_send(
                session, task, grant, account, row, claim, now
            )
            if dispatch is not None:
                _audit(row, "email_authorize_send", "permitted")
            return dispatch
        if (
            task is None
            or grant is None
            or grant.id != row.grant_id
            or grant.held_at is not None
            or task.state != State.ENABLED
        ):
            _transition(row, "canceled", now, Reason.GRANT_REVOKED)
            _audit(row, "authorize", Reason.GRANT_REVOKED)
            return None
        if (
            task.owner_id != identity.actor
            or row.actor_id != identity.actor
            or grant.actor_id != identity.actor
            or grant.bot_id != identity.bot
            or grant.chat_id <= 0
            or grant.action != "send_reminder"
            or task.task_type != row.task_type
            or row.task_type != claim.task_type
        ):
            _transition(row, "canceled", now, Reason.SCOPE_DENIED)
            _audit(row, "authorize", Reason.SCOPE_DENIED)
            return None
        if not registered:
            _transition(row, "failed", now, Reason.UNSUPPORTED_TYPE)
            _audit(row, "authorize", Reason.UNSUPPORTED_TYPE)
            return None
        previous = await session.scalar(
            select(AttemptRow)
            .where(AttemptRow.occurrence_id == row.id)
            .order_by(AttemptRow.number.desc())
            .limit(1)
        )
        budget = float(OWNERSHIP_SECONDS)
        number = 1
        if previous is None:
            try:
                due = due_slots(task.schedule(), row.due_at, now).due
            except (InvalidSchedule, ValueError):
                _hold(task, grant, now, Reason.SCHEDULE_INVALID)
                _transition(row, "failed", now, Reason.SCHEDULE_INVALID)
                _audit(row, "schedule", Reason.SCHEDULE_INVALID)
                return None
            if due != row.due_at:
                _transition(row, "missed", now, Reason.SUPERSEDED)
                _audit(row, "schedule", Reason.SUPERSEDED)
                return None
        else:
            first = await session.get(AttemptRow, (row.id, 1))
            assert first is not None
            remaining = (first.started_at + RETRY_WINDOW - now).total_seconds()
            if (
                previous.number >= 3
                or remaining <= 0
                or previous.status != ResultKind.TEMPORARY
            ):
                _transition(row, "failed", now, Reason.RETRY_EXHAUSTED)
                _audit(row, "retry", Reason.RETRY_EXHAUSTED)
                return None
            budget = min(budget, remaining)
            number = previous.number + 1
        row.status = "dispatching"
        row.claim_until = now + timedelta(seconds=budget)
        row.updated_at = now
        session.add(
            AttemptRow(
                occurrence_id=row.id,
                number=number,
                dispatch_token=claim.token,
                started_at=now,
                status="dispatching",
            )
        )
        _audit(row, "authorize", "permitted")
        return Dispatch(
            claim,
            ReminderScope(grant.actor_id, grant.bot_id, grant.chat_id),
            task.reminder_text,
            number,
            budget,
        )

    async def _verify_intent(self, dispatch: Dispatch) -> bool:
        try:
            async with self._session() as session:
                row = await session.get(OccurrenceRow, dispatch.claim.occurrence_id)
                attempt = await session.get(
                    AttemptRow, (dispatch.claim.occurrence_id, dispatch.attempt)
                )
                batch = (
                    await session.get(MailBatchRow, dispatch.batch_id)
                    if dispatch.batch_id is not None
                    else None
                )
                now = await database_now(session)
                return (
                    self._owns(row, dispatch.claim, now, "dispatching")
                    and attempt is not None
                    and attempt.dispatch_token == dispatch.claim.token
                    and attempt.batch_id == dispatch.batch_id
                    and (
                        dispatch.batch_id is None
                        or (
                            batch is not None
                            and batch.status == "dispatching"
                            and batch.task_id == dispatch.claim.task_id
                        )
                    )
                    and attempt.status == "dispatching"
                )
        except SQLAlchemyError:
            return False

    async def finish(self, dispatch: Dispatch, result: DeliveryResult) -> bool:
        try:
            async with self._session.begin() as session:
                claim = dispatch.claim
                task, grant, row = await self._lock_run(
                    session, claim.task_id, claim.occurrence_id
                )
                now = await database_now(session)
                if not self._owns(row, claim, now, "dispatching") or row is None:
                    return False
                batch = (
                    await session.get(
                        MailBatchRow, dispatch.batch_id, with_for_update=True
                    )
                    if dispatch.batch_id is not None
                    else None
                )
                attempt = await session.get(
                    AttemptRow, (row.id, dispatch.attempt), with_for_update=True
                )
                if (
                    attempt is None
                    or attempt.status != "dispatching"
                    or attempt.dispatch_token != claim.token
                    or attempt.batch_id != dispatch.batch_id
                ):
                    return False
                if dispatch.batch_id is not None:
                    if (
                        batch is None
                        or batch.status != "dispatching"
                        or batch.task_id != row.task_id
                    ):
                        return False
                    account = await self._account(session, task)
                    email_repository.record_send(
                        task, grant, account, row, batch, attempt, result, now
                    )
                else:
                    await self._record_result(
                        session, task, grant, row, attempt, result, now
                    )
                return True
        except SQLAlchemyError:
            # A result-write failure never grants permission to repeat the provider call.
            return False

    async def recover(self, identity: WorkerIdentity) -> int:
        try:
            async with self._session() as session:
                candidates = (
                    await session.execute(
                        select(OccurrenceRow.task_id, OccurrenceRow.id)
                        .where(
                            OccurrenceRow.actor_id == identity.actor,
                            OccurrenceRow.status == "dispatching",
                            OccurrenceRow.claim_until <= func.clock_timestamp(),
                        )
                        .order_by(OccurrenceRow.claim_until, OccurrenceRow.id)
                        .limit(PAGE_LIMIT)
                    )
                ).all()
            recovered = 0
            for task_id, occurrence_id in candidates:
                async with self._session.begin() as session:
                    task, grant, row = await self._lock_run(
                        session, task_id, occurrence_id
                    )
                    now = await database_now(session)
                    if (
                        row is None
                        or row.status != "dispatching"
                        or row.claim_until is None
                        or row.claim_until > now
                    ):
                        continue
                    attempt = await session.scalar(
                        select(AttemptRow).where(
                            AttemptRow.occurrence_id == row.id,
                            AttemptRow.dispatch_token == row.claim_token,
                        )
                    )
                    assert attempt is not None and attempt.status == "dispatching"
                    result = DeliveryResult(
                        ResultKind.UNCERTAIN, Reason.DISPATCH_EXPIRED
                    )
                    if attempt.batch_id is not None:
                        batch = await session.get(
                            MailBatchRow, attempt.batch_id, with_for_update=True
                        )
                        assert batch is not None and batch.status == "dispatching"
                        account = await self._account(session, task)
                        email_repository.record_send(
                            task, grant, account, row, batch, attempt, result, now
                        )
                    else:
                        await self._record_result(
                            session, task, grant, row, attempt, result, now
                        )
                    _audit(row, "recover", "review_required")
                    recovered += 1
            return recovered
        except SQLAlchemyError:
            raise StoreUnavailable from None

    @staticmethod
    async def _record_result(
        session: AsyncSession,
        task: TaskRow | None,
        grant: GrantRow | None,
        row: OccurrenceRow,
        attempt: AttemptRow,
        result: DeliveryResult,
        now: datetime,
    ) -> None:
        kind, reason = result.kind, result.reason or Reason.REJECTED
        attempt.finished_at = max(now, attempt.started_at)
        if kind == ResultKind.DELIVERED:
            reference = result.reference
            if reference is not None and re.fullmatch(
                r"[A-Za-z0-9._:-]{1,64}", reference
            ):
                attempt.status = kind
                attempt.provider_reference = reference
                _transition(row, "delivered", now)
                return
            kind, reason = ResultKind.UNCERTAIN, Reason.DELIVERY_UNKNOWN
        attempt.status = kind
        attempt.reason = reason
        if kind == ResultKind.UNCERTAIN:
            _hold(task, grant, now, reason)
            _transition(row, "review_required", now, reason)
        elif kind == ResultKind.TEMPORARY:
            if (
                task is None
                or grant is None
                or task.state != State.ENABLED
                or grant.id != row.grant_id
                or grant.held_at is not None
            ):
                _transition(row, "canceled", now, Reason.GRANT_REVOKED)
                return
            first = await session.get(AttemptRow, (row.id, 1))
            assert first is not None
            retry = next_retry(
                first.started_at, now, attempt.number, result.retry_after
            )
            if retry is not None:
                _transition(row, "retry_wait", now, ready_at=retry)
            else:
                _transition(row, "failed", now, Reason.RETRY_EXHAUSTED)
        else:
            _transition(row, "failed", now, reason)

    @staticmethod
    async def _lock_run(
        session: AsyncSession,
        task_id: UUID,
        occurrence_id: UUID,
    ) -> tuple[TaskRow | None, GrantRow | None, OccurrenceRow | None]:
        task = await session.get(TaskRow, task_id, with_for_update=True)
        grant = (
            await session.get(GrantRow, task_id, with_for_update=True)
            if task is not None
            else None
        )
        await PostgresScheduledStore._account(session, task)
        row = await session.get(OccurrenceRow, occurrence_id, with_for_update=True)
        return task, grant, row

    @staticmethod
    async def _account(
        session: AsyncSession, task: TaskRow | None
    ) -> LockedEmailAccount | None:
        if task is None or task.email_account_id is None:
            return None
        return await lock_email_account(session, task.email_account_id)

    @staticmethod
    def _owns(
        row: OccurrenceRow | None, claim: Claim, now: datetime, status: str
    ) -> bool:
        return bool(
            row is not None
            and row.task_id == claim.task_id
            and row.actor_id == claim.actor
            and row.status == status
            and row.claim_token == claim.token
            and row.claim_until is not None
            and row.claim_until > now
        )
