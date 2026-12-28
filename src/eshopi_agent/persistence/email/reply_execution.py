"""PostgreSQL transactions for Worker reply operations and their results."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.integrations.imap import Endpoint, RecentMessage
from eshopi_agent.persistence.database import PostgresStore, database_now
from eshopi_agent.persistence.email.account_models import EmailAccountRow
from eshopi_agent.persistence.email.credentials import read_bound_password
from eshopi_agent.persistence.email.draft_feedback import clear_feedback_comment
from eshopi_agent.persistence.email.reply_authorization import (
    active_grant,
    locked_source,
)
from eshopi_agent.persistence.email.reply_models import (
    ReplyDraftPayloadRow,
    ReplyDraftRow,
    ReplyOperationInputRow,
    ReplyOperationRow,
    ReplyReferenceRow,
    source_columns,
)
from eshopi_agent.persistence.prompts.versions import selected_prompt
from eshopi_agent.shared.email_execution import ModelObservation
from eshopi_agent.shared.email_message import ReplyEnvelope
from eshopi_agent.worker.credential_crypto import Binding, CredentialCipher


@dataclass(frozen=True)
class ReplyClaim:
    id: UUID
    token: UUID
    kind: str


@dataclass(frozen=True)
class ReplySourceAccess:
    endpoint: Endpoint
    password: str = field(repr=False)
    uidvalidity: int | None
    uid: int | None


async def _settle_reply_operation(
    session: AsyncSession,
    operation: ReplyOperationRow,
    now: datetime,
    state: str,
    reason: str | None = None,
    *,
    observation: ModelObservation | None = None,
) -> None:
    operation.state = state
    operation.safe_reason = reason
    operation.settled_at = now
    operation.claim_token = None
    operation.lease_until = None
    if observation is not None:
        operation.model_id = observation.model_id
        operation.model_duration_ms = observation.duration_ms
    await session.execute(
        delete(ReplyOperationInputRow).where(
            ReplyOperationInputRow.operation_id == operation.id
        )
    )


@dataclass(frozen=True)
class ReplyModelDispatch:
    instructions: str = field(repr=False)
    facts: list[str] = field(repr=False)
    language: str | None
    prompt: str = field(repr=False)


class PostgresReplyWorker(PostgresStore):
    async def claim_next_operation(self, actor: int, bot: int) -> ReplyClaim | None:
        async with self._session.begin() as session:
            now = await database_now(session)
            operation = await session.scalar(
                select(ReplyOperationRow)
                .where(
                    ReplyOperationRow.state.in_(("queued", "claimed")),
                    or_(
                        ReplyOperationRow.state == "queued",
                        ReplyOperationRow.lease_until <= now,
                    ),
                )
                .order_by(ReplyOperationRow.created_at, ReplyOperationRow.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if operation is None:
                return None
            if (operation.actor_id, operation.bot_id) != (actor, bot):
                await _settle_reply_operation(session, operation, now, "revoked")
            elif operation.model_dispatched_at is not None:
                await _settle_reply_operation(
                    session, operation, now, "failed", "generation_unverified"
                )
            elif operation.eligible_until <= now:
                await _settle_reply_operation(session, operation, now, "expired")
            else:
                operation.state = "claimed"
                operation.claim_token = uuid4()
                operation.lease_until = now + timedelta(seconds=45)
                return ReplyClaim(operation.id, operation.claim_token, operation.kind)
            return None

    @staticmethod
    async def _lock_authorized_claim(
        session: AsyncSession, claim: ReplyClaim
    ) -> tuple[ReplyOperationRow | None, datetime]:
        operation = await session.get(ReplyOperationRow, claim.id)
        if operation is None:
            return None, await database_now(session)
        valid = (
            await locked_source(session, operation, operation.uidvalidity) is not None
        )
        if valid and operation.kind != "discover":
            valid = (
                operation.reply_ai_grant_id is not None
                and await active_grant(session, operation, operation.reply_ai_grant_id)
                is not None
            )
        await session.refresh(operation, with_for_update=True)
        now = await database_now(session)
        if (
            operation.state != "claimed"
            or operation.claim_token != claim.token
            or not operation.lease_until
            or operation.lease_until <= now
        ):
            return None, now
        if not valid:
            await _settle_reply_operation(session, operation, now, "revoked")
            return None, now
        if operation.eligible_until <= now:
            await _settle_reply_operation(session, operation, now, "expired")
            return None, now
        return operation, now

    async def authorize_source_read(
        self, claim: ReplyClaim, cipher: CredentialCipher
    ) -> ReplySourceAccess | None:
        async with self._session.begin() as session:
            operation, _ = await self._lock_authorized_claim(session, claim)
            if operation is None:
                return None
            account = await session.get(EmailAccountRow, operation.account_id)
            if account is None:
                return None
            password = await read_bound_password(
                session, cipher, Binding("imap", account.id, account.host, account.port)
            )
            return ReplySourceAccess(
                Endpoint(account.host, account.port, account.login),
                password,
                operation.uidvalidity,
                operation.uid,
            )

    async def record_model_dispatch(
        self, claim: ReplyClaim
    ) -> ReplyModelDispatch | None:
        async with self._session.begin() as session:
            operation, now = await self._lock_authorized_claim(session, claim)
            if (
                operation is None
                or operation.kind == "discover"
                or operation.model_dispatched_at is not None
            ):
                return None
            reply_inputs = await session.get(ReplyOperationInputRow, operation.id)
            if reply_inputs is None:
                await _settle_reply_operation(
                    session, operation, now, "failed", "generation_unavailable"
                )
                return None
            prompt = await selected_prompt(
                session, "reply", operation.prompt_version_id
            )
            if prompt is None:
                await _settle_reply_operation(
                    session, operation, now, "failed", "generation_unavailable"
                )
                return None
            operation.prompt_version_id = prompt.id
            operation.model_dispatched_at = now
            return ReplyModelDispatch(
                instructions=reply_inputs.instructions,
                facts=reply_inputs.facts,
                language=reply_inputs.language,
                prompt=prompt.instructions,
            )

    async def record_failure(
        self,
        claim: ReplyClaim,
        reason: str,
        observation: ModelObservation | None = None,
    ) -> None:
        async with self._session.begin() as session:
            operation, now = await self._lock_authorized_claim(session, claim)
            if operation is not None:
                await _settle_reply_operation(
                    session, operation, now, "failed", reason, observation=observation
                )

    async def publish_recent_references(
        self, claim: ReplyClaim, namespace: int, messages: list[RecentMessage]
    ) -> None:
        async with self._session.begin() as session:
            operation, now = await self._lock_authorized_claim(session, claim)
            if operation is None or operation.kind != "discover":
                return
            for message in messages:
                session.add(
                    ReplyReferenceRow(
                        **source_columns(operation),
                        id=uuid4(),
                        operation_id=operation.id,
                        uidvalidity=namespace,
                        uid=message.uid,
                        subject=message.subject,
                        received_at=message.received_at,
                        expires_at=now + timedelta(hours=24),
                    )
                )
            await _settle_reply_operation(session, operation, now, "completed")

    async def publish_generated_draft(
        self,
        claim: ReplyClaim,
        body: str,
        envelope: ReplyEnvelope | None,
        courtesy_spans: tuple[int, ...] = (),
        *,
        observation: ModelObservation | None = None,
    ) -> None:
        async with self._session.begin() as session:
            operation, now = await self._lock_authorized_claim(session, claim)
            if operation is None or operation.model_dispatched_at is None:
                return
            if operation.kind == "regenerate":
                draft = await session.get(
                    ReplyDraftRow, operation.draft_id, with_for_update=True
                )
                if (
                    draft is None
                    or draft.state != "open"
                    or draft.revision != operation.draft_revision
                    or draft.expires_at <= now
                ):
                    await _settle_reply_operation(
                        session,
                        operation,
                        now,
                        "failed",
                        "draft_changed",
                        observation=observation,
                    )
                    return
            else:
                existing = await session.scalar(
                    select(ReplyDraftRow)
                    .where(
                        ReplyDraftRow.account_id == operation.account_id,
                        ReplyDraftRow.account_generation
                        == operation.account_generation,
                        ReplyDraftRow.actor_id == operation.actor_id,
                        ReplyDraftRow.chat_id == operation.chat_id,
                        ReplyDraftRow.bot_id == operation.bot_id,
                        ReplyDraftRow.uidvalidity == operation.uidvalidity,
                        ReplyDraftRow.uid == operation.uid,
                        ReplyDraftRow.state == "open",
                    )
                    .with_for_update()
                )
                if existing is not None:
                    if (
                        existing.expires_at > now
                        and existing.reply_ai_grant_id == operation.reply_ai_grant_id
                    ):
                        operation.draft_id = existing.id
                        operation.result_draft_revision = existing.revision
                        await _settle_reply_operation(
                            session,
                            operation,
                            now,
                            "completed",
                            observation=observation,
                        )
                        return
                    existing.state = "expired"
                    await clear_feedback_comment(
                        session, existing.id, existing.revision
                    )
                    await session.execute(
                        delete(ReplyDraftPayloadRow).where(
                            ReplyDraftPayloadRow.draft_id == existing.id
                        )
                    )
                    await session.flush()
                draft = ReplyDraftRow(
                    **source_columns(operation),
                    id=uuid4(),
                    revision=0,
                    state="open",
                    created_at=now,
                    uidvalidity=operation.uidvalidity,
                    uid=operation.uid,
                    reply_ai_grant_id=operation.reply_ai_grant_id,
                )
                session.add(draft)
            if operation.kind == "regenerate":
                await clear_feedback_comment(session, draft.id, draft.revision)
            draft.revision += 1
            draft.updated_at = now
            draft.expires_at = now + timedelta(days=7)
            draft.safe_reason = None if envelope else "reply_metadata_invalid"
            operation.draft_id = draft.id
            operation.result_draft_revision = draft.revision
            await session.flush()
            payload = await session.get(ReplyDraftPayloadRow, draft.id)
            if payload is None:
                payload = ReplyDraftPayloadRow(draft_id=draft.id)
                session.add(payload)
            payload.body = body
            payload.courtesy_spans = list(courtesy_spans) if courtesy_spans else None
            payload.recipient = envelope.recipient if envelope else None
            payload.subject = envelope.subject if envelope else None
            payload.in_reply_to = envelope.thread.parent if envelope else None
            payload.references = list(envelope.thread.references) if envelope else None
            await _settle_reply_operation(
                session, operation, now, "completed", observation=observation
            )

    async def expire_reply_data(self) -> None:
        async with self._session.begin() as session:
            now = await database_now(session)
            operations = (
                await session.scalars(
                    select(ReplyOperationRow)
                    .where(
                        ReplyOperationRow.state.in_(("queued", "claimed")),
                        ReplyOperationRow.eligible_until <= now,
                    )
                    .order_by(ReplyOperationRow.eligible_until)
                    .limit(100)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for operation in operations:
                if operation.model_dispatched_at is None:
                    await _settle_reply_operation(session, operation, now, "expired")
                else:
                    await _settle_reply_operation(
                        session, operation, now, "failed", "generation_unverified"
                    )
            expired_reference_ids = (
                select(ReplyReferenceRow.id)
                .where(ReplyReferenceRow.expires_at <= now)
                .limit(100)
            )
            await session.execute(
                delete(ReplyReferenceRow).where(
                    ReplyReferenceRow.id.in_(expired_reference_ids)
                )
            )
            drafts = (
                await session.scalars(
                    select(ReplyDraftRow)
                    .where(
                        ReplyDraftRow.state == "open",
                        ReplyDraftRow.expires_at <= now,
                    )
                    .limit(100)
                    .with_for_update(skip_locked=True)
                )
            ).all()
            for draft in drafts:
                draft.state = "expired"
                draft.updated_at = now
                await clear_feedback_comment(session, draft.id, draft.revision)
                await session.execute(
                    delete(ReplyDraftPayloadRow).where(
                        ReplyDraftPayloadRow.draft_id == draft.id
                    )
                )
