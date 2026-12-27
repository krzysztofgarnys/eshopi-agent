"""Claim and settle bounded mailbox operations using durable fences."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.persistence.email.draft_feedback import clear_feedback_comment
from eshopi_agent.persistence.prompts.versions import selected_prompt
from eshopi_agent.shared.database import PostgresStore, database_now
from eshopi_agent.shared.email_execution import ModelObservation
from eshopi_agent.shared.email_reply import (
    ReplyDraftPayloadRow,
    ReplyDraftRow,
    ReplyEnvelope,
    ReplyOperationInputRow,
    ReplyOperationRow,
    ReplyReferenceRow,
    source_columns,
)
from eshopi_agent.shared.email_reply_authorization import active_grant, locked_source
from eshopi_agent.shared.rows import EmailAccountRow
from eshopi_agent.worker.credential_crypto import Binding, CredentialCipher
from eshopi_agent.worker.credential_store import read_password
from eshopi_agent.worker.email_imap import Endpoint, RecentMessage


@dataclass(frozen=True)
class ReplyClaim:
    id: UUID
    token: UUID
    kind: str


@dataclass(frozen=True)
class ReadInput:
    endpoint: Endpoint
    password: str = field(repr=False)
    uidvalidity: int | None
    uid: int | None


async def settle(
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
class DispatchInput:
    inputs: ReplyOperationInputRow
    prompt: str = field(repr=False)


class PostgresReplyWorker(PostgresStore):
    async def claim(self, actor: int, bot: int) -> ReplyClaim | None:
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
                await settle(session, operation, now, "revoked")
            elif operation.model_dispatched_at is not None:
                await settle(session, operation, now, "failed", "generation_unverified")
            elif operation.eligible_until <= now:
                await settle(session, operation, now, "expired")
            else:
                operation.state = "claimed"
                operation.claim_token = uuid4()
                operation.lease_until = now + timedelta(seconds=45)
                return ReplyClaim(operation.id, operation.claim_token, operation.kind)
            return None

    @staticmethod
    async def _check(
        session: AsyncSession, claim: ReplyClaim
    ) -> tuple[ReplyOperationRow | None, datetime]:
        row = await session.get(ReplyOperationRow, claim.id)
        if row is None:
            return None, await database_now(session)
        valid = await locked_source(session, row, row.uidvalidity) is not None
        if valid and row.kind != "discover":
            valid = (
                row.reply_ai_grant_id is not None
                and await active_grant(session, row, row.reply_ai_grant_id) is not None
            )
        await session.refresh(row, with_for_update=True)
        now = await database_now(session)
        if (
            row.state != "claimed"
            or row.claim_token != claim.token
            or not row.lease_until
            or row.lease_until <= now
        ):
            return None, now
        if not valid:
            await settle(session, row, now, "revoked")
            return None, now
        if row.eligible_until <= now:
            await settle(session, row, now, "expired")
            return None, now
        return row, now

    async def prepare(
        self, claim: ReplyClaim, cipher: CredentialCipher
    ) -> ReadInput | None:
        async with self._session.begin() as session:
            row, _ = await self._check(session, claim)
            if row is None:
                return None
            account = await session.get(EmailAccountRow, row.account_id)
            if account is None:
                return None
            password = await read_password(
                session, cipher, Binding("imap", account.id, account.host, account.port)
            )
            return ReadInput(
                Endpoint(account.host, account.port, account.login),
                password,
                row.uidvalidity,
                row.uid,
            )

    async def dispatch(self, claim: ReplyClaim) -> DispatchInput | None:
        async with self._session.begin() as session:
            row, now = await self._check(session, claim)
            if (
                row is None
                or row.kind == "discover"
                or row.model_dispatched_at is not None
            ):
                return None
            inputs = await session.get(ReplyOperationInputRow, row.id)
            if inputs is None:
                await settle(session, row, now, "failed", "generation_unavailable")
                return None
            prompt = await selected_prompt(session, "reply", row.prompt_version_id)
            if prompt is None:
                await settle(session, row, now, "failed", "generation_unavailable")
                return None
            row.prompt_version_id = prompt.id
            row.model_dispatched_at = now
            return DispatchInput(inputs, prompt.instructions)

    async def fail(
        self,
        claim: ReplyClaim,
        reason: str,
        observation: ModelObservation | None = None,
    ) -> None:
        async with self._session.begin() as session:
            row, now = await self._check(session, claim)
            if row is not None:
                await settle(
                    session, row, now, "failed", reason, observation=observation
                )

    async def publish_recent(
        self, claim: ReplyClaim, namespace: int, messages: list[RecentMessage]
    ) -> None:
        async with self._session.begin() as session:
            row, now = await self._check(session, claim)
            if row is None or row.kind != "discover":
                return
            for message in messages:
                session.add(
                    ReplyReferenceRow(
                        **source_columns(row),
                        id=uuid4(),
                        operation_id=row.id,
                        uidvalidity=namespace,
                        uid=message.uid,
                        subject=message.subject,
                        received_at=message.received_at,
                        expires_at=now + timedelta(hours=24),
                    )
                )
            await settle(session, row, now, "completed")

    async def publish_draft(
        self,
        claim: ReplyClaim,
        body: str,
        envelope: ReplyEnvelope | None,
        courtesy_spans: tuple[int, ...] = (),
        *,
        observation: ModelObservation | None = None,
    ) -> None:
        async with self._session.begin() as session:
            row, now = await self._check(session, claim)
            if row is None or row.model_dispatched_at is None:
                return
            if row.kind == "regenerate":
                draft = await session.get(
                    ReplyDraftRow, row.draft_id, with_for_update=True
                )
                if (
                    draft is None
                    or draft.state != "open"
                    or draft.revision != row.draft_revision
                    or draft.expires_at <= now
                ):
                    await settle(
                        session,
                        row,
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
                        ReplyDraftRow.account_id == row.account_id,
                        ReplyDraftRow.account_generation == row.account_generation,
                        ReplyDraftRow.actor_id == row.actor_id,
                        ReplyDraftRow.chat_id == row.chat_id,
                        ReplyDraftRow.bot_id == row.bot_id,
                        ReplyDraftRow.uidvalidity == row.uidvalidity,
                        ReplyDraftRow.uid == row.uid,
                        ReplyDraftRow.state == "open",
                    )
                    .with_for_update()
                )
                if existing is not None:
                    if (
                        existing.expires_at > now
                        and existing.reply_ai_grant_id == row.reply_ai_grant_id
                    ):
                        row.draft_id = existing.id
                        row.result_draft_revision = existing.revision
                        await settle(
                            session, row, now, "completed", observation=observation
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
                    **source_columns(row),
                    id=uuid4(),
                    revision=0,
                    state="open",
                    created_at=now,
                    uidvalidity=row.uidvalidity,
                    uid=row.uid,
                    reply_ai_grant_id=row.reply_ai_grant_id,
                )
                session.add(draft)
            if row.kind == "regenerate":
                await clear_feedback_comment(session, draft.id, draft.revision)
            draft.revision += 1
            draft.updated_at = now
            draft.expires_at = now + timedelta(days=7)
            draft.safe_reason = None if envelope else "reply_metadata_invalid"
            row.draft_id = draft.id
            row.result_draft_revision = draft.revision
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
            await settle(session, row, now, "completed", observation=observation)

    async def maintain(self) -> None:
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
                    await settle(session, operation, now, "expired")
                else:
                    await settle(
                        session, operation, now, "failed", "generation_unverified"
                    )
            expired = (
                select(ReplyReferenceRow.id)
                .where(ReplyReferenceRow.expires_at <= now)
                .limit(100)
            )
            await session.execute(
                delete(ReplyReferenceRow).where(ReplyReferenceRow.id.in_(expired))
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
