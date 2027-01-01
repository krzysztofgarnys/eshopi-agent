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

from eshopi_agent.integrations.imap import FailureKind, MailboxSnapshot
from eshopi_agent.persistence.database import PostgresStore, database_now
from eshopi_agent.persistence.email import classification, monitoring, recovery
from eshopi_agent.persistence.email.account_models import (
    EmailAccountRow,
    LockedEmailAccount,
    lock_email_account,
)
from eshopi_agent.persistence.email.monitoring import ReadPermit
from eshopi_agent.persistence.email.monitoring_models import MailBatchRow
from eshopi_agent.persistence.tasks.attempt_models import AttemptRow
from eshopi_agent.persistence.tasks.models import (
    GrantRow,
    MissedRow,
    OccurrenceRow,
    TaskRow,
)
from eshopi_agent.persistence.tasks.run_state import (
    hold_scheduled_task,
    stage_missed_local_time_gap,
    update_occurrence_status,
)
from eshopi_agent.persistence.workflows.models import WorkflowRunRow
from eshopi_agent.persistence.workflows.runs import enqueue_workflow_occurrence
from eshopi_agent.persistence.workflows.schedules import (
    active_workflow_binding,
    workflow_run_blocks_slot,
    workflow_scope_matches,
)
from eshopi_agent.shared.classification import Result
from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.shared.scheduling import InvalidSchedule, due_slots
from eshopi_agent.shared.tasks import (
    CLASSIFY_AND_NOTIFY,
    EMAIL_MONITOR,
    ReminderScope,
    State,
    StoreUnavailable,
)
from eshopi_agent.worker.credential_crypto import CredentialCipher
from eshopi_agent.worker.email_classification import Work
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
from eshopi_agent.workflows.schedule import WORKFLOW
from eshopi_agent.workflows.skills import WORKFLOW_SKILLS, SkillRegistry

# Keep the logger name used by the Worker log filter.
LOG = logging.getLogger("eshopi_agent.worker.repository")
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
        workflow_skills: SkillRegistry = WORKFLOW_SKILLS,
    ) -> None:
        super().__init__(url)
        self._credential_cipher = cipher
        self._classification_enabled = classification_enabled
        self._workflow_skills = workflow_skills

    async def materialize(self, identity: WorkerIdentity) -> int:
        """Create due occurrences and advance each task cursor in a single transaction."""
        scope = Scope(identity.actor, identity.actor, identity.bot)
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
                    TaskRow.state,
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
                    TaskRow.task_type != WORKFLOW,
                    and_(
                        workflow_scope_matches(scope),
                        ~workflow_run_blocks_slot(TaskRow.id, GrantRow.id).correlate(
                            TaskRow, GrantRow
                        ),
                    ),
                ),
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
                materialized = 0
                for task in tasks:
                    grant = await session.get(GrantRow, task.id, with_for_update=True)
                    if (
                        grant is None
                        or task.next_due_at is None
                        or grant.held_at is not None
                    ):
                        continue
                    if task.task_type == WORKFLOW and (
                        await active_workflow_binding(session, scope, task, grant)
                        is None
                        or await session.scalar(
                            select(workflow_run_blocks_slot(task.id, grant.id))
                        )
                    ):
                        continue
                    await self._materialize_task_occurrence(session, task, grant, now)
                    materialized += 1
                return materialized
        except SQLAlchemyError:
            raise StoreUnavailable from None

    @staticmethod
    async def _materialize_task_occurrence(
        session: AsyncSession, task: TaskRow, grant: GrantRow, now: datetime
    ) -> None:
        cursor = task.next_due_at
        assert cursor is not None
        if cursor > now:
            return
        try:
            slots = due_slots(task.schedule(), cursor, now)
        except ValueError:
            hold_scheduled_task(task, grant, now, Reason.SCHEDULE_INVALID)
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
            stage_missed_local_time_gap(session, task, grant, slots.gap, now)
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
        """Lease ready work or reclaim expired pre-dispatch work with a new token."""
        scope = Scope(identity.actor, identity.actor, identity.bot)
        workflow_is_in_scope = (
            select(TaskRow.id)
            .join(GrantRow, GrantRow.task_id == TaskRow.id)
            .where(
                TaskRow.id == OccurrenceRow.task_id,
                GrantRow.id == OccurrenceRow.grant_id,
                workflow_scope_matches(scope),
            )
            .correlate(OccurrenceRow)
            .exists()
        )
        statement = (
            select(OccurrenceRow)
            .where(
                OccurrenceRow.actor_id == identity.actor,
                or_(OccurrenceRow.task_type != WORKFLOW, workflow_is_in_scope),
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

    async def handoff_workflow(
        self, claim: Claim, identity: WorkerIdentity
    ) -> UUID | None:
        if claim.task_type != WORKFLOW or claim.actor != identity.actor:
            return None
        scope = Scope(identity.actor, identity.actor, identity.bot)
        run_id = None
        try:
            async with self._session.begin() as session:
                task, grant, row = await self._lock_occurrence_scope(
                    session, claim.task_id, claim.occurrence_id
                )
                now = await database_now(session)
                if (
                    task is None
                    or grant is None
                    or row is None
                    or row.task_type != WORKFLOW
                    or row.actor_id != identity.actor
                    or row.grant_id != grant.id
                    or not self._owns_occurrence_claim(row, claim, now, "claimed")
                ):
                    return None
                binding = await active_workflow_binding(session, scope, task, grant)
                if binding is None:
                    return None
                if await session.scalar(
                    select(workflow_run_blocks_slot(task.id, grant.id))
                ):
                    update_occurrence_status(row, "canceled", now, Reason.SUPERSEDED)
                    return None
                run_id = await enqueue_workflow_occurrence(
                    session, scope, binding, row, now, self._workflow_skills
                )
                # Resource approval checks can wait on locks. Never publish under an expired claim.
                now = await database_now(session)
                if not self._owns_occurrence_claim(row, claim, now, "claimed"):
                    await session.rollback()
                    return None
                if run_id is None:
                    update_occurrence_status(
                        row, "failed", now, Reason.UNSUPPORTED_TYPE
                    )
                    return None
                update_occurrence_status(row, "completed", now, "workflow_enqueued")
            _audit(row, "workflow_handoff", "workflow_enqueued")
            return run_id
        except SQLAlchemyError:
            if run_id is None:
                raise StoreUnavailable from None
            try:
                async with self._session() as session:
                    return (
                        await session.execute(
                            select(WorkflowRunRow.id)
                            .join(
                                OccurrenceRow,
                                OccurrenceRow.id == WorkflowRunRow.occurrence_id,
                            )
                            .where(
                                WorkflowRunRow.id == run_id,
                                WorkflowRunRow.trigger_kind == "scheduled",
                                WorkflowRunRow.actor_id == scope.actor,
                                WorkflowRunRow.chat_id == scope.chat,
                                WorkflowRunRow.bot_id == scope.bot,
                                WorkflowRunRow.schedule_task_id == claim.task_id,
                                OccurrenceRow.id == claim.occurrence_id,
                                OccurrenceRow.status == "completed",
                                OccurrenceRow.reason == "workflow_enqueued",
                            )
                        )
                    ).scalar_one_or_none()
            except SQLAlchemyError:
                return None

    async def prepare_email_read(
        self, claim: Claim, identity: WorkerIdentity
    ) -> ReadPermit | None:
        try:
            async with self._session.begin() as session:
                task, grant, row = await self._lock_occurrence_scope(
                    session, claim.task_id, claim.occurrence_id
                )
                now = await database_now(session)
                if row is None or not self._owns_occurrence_claim(
                    row, claim, now, "claimed"
                ):
                    return None
                account = await self._lock_task_email_account(session, task)
                if not monitoring.mailbox_access_is_authorized(
                    task, grant, account, row, identity
                ):
                    update_occurrence_status(row, "canceled", now, Reason.SCOPE_DENIED)
                    _audit(row, "email_authorize", Reason.SCOPE_DENIED)
                    return None
                assert task is not None and grant is not None and account is not None
                if (
                    grant.action == CLASSIFY_AND_NOTIFY
                    and not self._classification_enabled
                ):
                    hold_scheduled_task(task, grant, now, "classification_unavailable")
                    update_occurrence_status(
                        row, "failed", now, "classification_unavailable"
                    )
                    return None
                return await monitoring.prepare_mailbox_access(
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
                task, grant, row = await self._lock_occurrence_scope(
                    session, claim.task_id, claim.occurrence_id
                )
                now = await database_now(session)
                if row is None or not self._owns_occurrence_claim(
                    row, claim, now, "claimed"
                ):
                    return
                account = await self._lock_task_email_account(session, task)
                if not monitoring.mailbox_access_is_authorized(
                    task, grant, account, row, identity
                ):
                    update_occurrence_status(row, "canceled", now, Reason.SCOPE_DENIED)
                    return
                assert task is not None and grant is not None
                await monitoring.persist_mailbox_read(
                    session, task, grant, row, permit, result, now
                )
        except SQLAlchemyError:
            # Never grant a send based on the in-memory result of an unknown commit.
            # The next permit or recovered claim consults only durable batches.
            raise StoreUnavailable from None

    @asynccontextmanager
    async def _classification_transaction(
        self, claim: Claim, identity: WorkerIdentity
    ) -> AsyncIterator[
        tuple[AsyncSession, classification.LockedClassificationScope] | None
    ]:
        if not self._classification_enabled:
            yield None
            return
        try:
            async with self._session.begin() as session:
                recovery_claim = claim.task_type == recovery.CLASSIFICATION_CLAIM
                if recovery_claim:
                    task, grant = await classification.lock_recovery_task_and_grant(
                        session, claim.task_id
                    )
                    occurrence = None
                else:
                    task, grant, occurrence = await self._lock_occurrence_scope(
                        session, claim.task_id, claim.occurrence_id
                    )
                account = await self._lock_task_email_account(session, task)
                now = await database_now(session)
                scope = await classification.authorize_classification_work(
                    session,
                    claim,
                    identity,
                    task,
                    grant,
                    occurrence,
                    account,
                    now,
                    recovery_claim=recovery_claim,
                    owns_occurrence=self._owns_occurrence_claim(
                        occurrence, claim, now, "claimed"
                    ),
                )
                yield (session, scope) if scope is not None else None
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def load_classification_work(
        self, claim: Claim, identity: WorkerIdentity
    ) -> Work | None:
        async with self._classification_transaction(claim, identity) as context:
            if context is None:
                return None
            session, scope = context
            return await classification.load_classification_work(
                session, scope, claim, self._credential_cipher
            )

    async def record_classification_dispatch(
        self, claim: Claim, identity: WorkerIdentity, work: Work
    ) -> str | None:
        async with self._classification_transaction(claim, identity) as context:
            if context is None:
                return None
            session, scope = context
            return await classification.pin_prompt_and_record_dispatch(
                session, scope, claim, work
            )

    async def persist_classification_result(
        self,
        claim: Claim,
        identity: WorkerIdentity,
        work: Work,
        result: Result,
        *,
        submitted: bool = False,
        namespace: int | None = None,
    ) -> None:
        async with self._classification_transaction(claim, identity) as context:
            if context is not None:
                session, scope = context
                await classification.persist_classification_result(
                    session,
                    scope,
                    claim,
                    work,
                    result,
                    submitted=submitted,
                    namespace=namespace,
                )

    async def claim_classification_recovery(
        self, identity: WorkerIdentity
    ) -> Claim | None:
        if not self._classification_enabled:
            return None
        try:
            async with self._session.begin() as session:
                return await classification.claim_due_recovery_work(
                    session, identity, LEASE
                )
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def release_classification_recovery(self, claim: Claim) -> None:
        try:
            async with self._session.begin() as session:
                await classification.release_recovery_claim(session, claim)
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def maintain_classifications(self) -> None:
        try:
            async with self._session.begin() as session:
                await classification.maintain_classification_work(session)
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def permit(
        self, claim: Claim, identity: WorkerIdentity, registered: bool
    ) -> Dispatch | None:
        """Authorize dispatch and durably record its attempt before the handler runs."""
        dispatch = None
        commit_attempted = False
        try:
            async with self._session() as session:
                task, grant, row = await self._lock_occurrence_scope(
                    session, claim.task_id, claim.occurrence_id
                )
                now = await database_now(session)
                if (
                    not self._owns_occurrence_claim(row, claim, now, "claimed")
                    or row is None
                ):
                    return None
                dispatch = await self._stage_dispatch_intent(
                    session, task, grant, row, claim, identity, registered, now
                )
                await session.flush()
                commit_attempted = True
                await session.commit()
                return dispatch
        except SQLAlchemyError:
            if commit_attempted and dispatch is not None:
                return (
                    dispatch
                    if await self._verify_committed_dispatch_intent(dispatch)
                    else None
                )
            raise StoreUnavailable from None

    async def _stage_dispatch_intent(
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
        if row.task_type == WORKFLOW:
            return None
        if row.task_type == EMAIL_MONITOR:
            if not registered:
                update_occurrence_status(row, "failed", now, Reason.UNSUPPORTED_TYPE)
                return None
            account = await self._lock_task_email_account(session, task)
            if not monitoring.mailbox_access_is_authorized(
                task, grant, account, row, identity
            ):
                update_occurrence_status(row, "canceled", now, Reason.SCOPE_DENIED)
                _audit(row, "email_authorize", Reason.SCOPE_DENIED)
                return None
            assert task is not None and grant is not None and account is not None
            if grant.action == CLASSIFY_AND_NOTIFY and not self._classification_enabled:
                hold_scheduled_task(task, grant, now, "classification_unavailable")
                update_occurrence_status(
                    row, "failed", now, "classification_unavailable"
                )
                return None
            dispatch = await monitoring.record_notification_dispatch(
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
            update_occurrence_status(row, "canceled", now, Reason.GRANT_REVOKED)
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
            update_occurrence_status(row, "canceled", now, Reason.SCOPE_DENIED)
            _audit(row, "authorize", Reason.SCOPE_DENIED)
            return None
        if not registered:
            update_occurrence_status(row, "failed", now, Reason.UNSUPPORTED_TYPE)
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
                hold_scheduled_task(task, grant, now, Reason.SCHEDULE_INVALID)
                update_occurrence_status(row, "failed", now, Reason.SCHEDULE_INVALID)
                _audit(row, "schedule", Reason.SCHEDULE_INVALID)
                return None
            if due != row.due_at:
                update_occurrence_status(row, "missed", now, Reason.SUPERSEDED)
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
                update_occurrence_status(row, "failed", now, Reason.RETRY_EXHAUSTED)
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

    async def _verify_committed_dispatch_intent(self, dispatch: Dispatch) -> bool:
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
                    self._owns_occurrence_claim(row, dispatch.claim, now, "dispatching")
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
        """Record the handler result while the dispatch token still owns the attempt."""
        try:
            async with self._session.begin() as session:
                claim = dispatch.claim
                task, grant, row = await self._lock_occurrence_scope(
                    session, claim.task_id, claim.occurrence_id
                )
                now = await database_now(session)
                if (
                    not self._owns_occurrence_claim(row, claim, now, "dispatching")
                    or row is None
                ):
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
                    account = await self._lock_task_email_account(session, task)
                    monitoring.persist_notification_outcome(
                        task, grant, account, row, batch, attempt, result, now
                    )
                else:
                    await self._apply_attempt_outcome(
                        session, task, grant, row, attempt, result, now
                    )
                return True
        except SQLAlchemyError:
            # A result-write failure never grants permission to repeat the provider call.
            return False

    async def recover(self, identity: WorkerIdentity) -> int:
        """Settle interrupted dispatches whose leases have expired."""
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
                    task, grant, row = await self._lock_occurrence_scope(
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
                        account = await self._lock_task_email_account(session, task)
                        monitoring.persist_notification_outcome(
                            task, grant, account, row, batch, attempt, result, now
                        )
                    else:
                        await self._apply_attempt_outcome(
                            session, task, grant, row, attempt, result, now
                        )
                    _audit(row, "recover", "review_required")
                    recovered += 1
            return recovered
        except SQLAlchemyError:
            raise StoreUnavailable from None

    @staticmethod
    async def _apply_attempt_outcome(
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
                update_occurrence_status(row, "delivered", now)
                return
            kind, reason = ResultKind.UNCERTAIN, Reason.DELIVERY_UNKNOWN
        attempt.status = kind
        attempt.reason = reason
        if kind == ResultKind.UNCERTAIN:
            hold_scheduled_task(task, grant, now, reason)
            update_occurrence_status(row, "review_required", now, reason)
        elif kind == ResultKind.TEMPORARY:
            if (
                task is None
                or grant is None
                or task.state != State.ENABLED
                or grant.id != row.grant_id
                or grant.held_at is not None
            ):
                update_occurrence_status(row, "canceled", now, Reason.GRANT_REVOKED)
                return
            first = await session.get(AttemptRow, (row.id, 1))
            assert first is not None
            retry = next_retry(
                first.started_at, now, attempt.number, result.retry_after
            )
            if retry is not None:
                update_occurrence_status(row, "retry_wait", now, ready_at=retry)
            else:
                update_occurrence_status(row, "failed", now, Reason.RETRY_EXHAUSTED)
        else:
            update_occurrence_status(row, "failed", now, reason)

    @staticmethod
    async def _lock_occurrence_scope(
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
        await PostgresScheduledStore._lock_task_email_account(session, task)
        row = await session.get(OccurrenceRow, occurrence_id, with_for_update=True)
        return task, grant, row

    @staticmethod
    async def _lock_task_email_account(
        session: AsyncSession, task: TaskRow | None
    ) -> LockedEmailAccount | None:
        if task is None or task.email_account_id is None:
            return None
        return await lock_email_account(session, task.email_account_id)

    @staticmethod
    def _owns_occurrence_claim(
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
