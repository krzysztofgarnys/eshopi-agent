"""Bot-role queries and writes for reply requests within the calling transaction."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.persistence.conversation.result_notifications import (
    register_result_notification,
)
from eshopi_agent.persistence.database import database_now
from eshopi_agent.persistence.email.account_models import (
    EmailAccountRow,
    lock_email_account,
)
from eshopi_agent.persistence.email.draft_feedback import clear_feedback_comment
from eshopi_agent.persistence.email.outbound_models import OutboundJobRow
from eshopi_agent.persistence.email.reply_authorization import (
    active_grant,
    locked_source,
    monitor_for_alias,
)
from eshopi_agent.persistence.email.reply_models import (
    ReplyAIGrantRow,
    ReplyDraftPayloadRow,
    ReplyDraftRow,
    ReplyOperationInputRow,
    ReplyOperationRow,
    ReplyReferenceRow,
    ReplyScopeColumns,
    ReplySourceColumns,
    source_columns,
)
from eshopi_agent.persistence.email.sender import load_enabled_sender
from eshopi_agent.persistence.tasks.models import ReceiptRow
from eshopi_agent.shared.conversation_views import Scope
from eshopi_agent.shared.outbound_email import EmailState


@dataclass(frozen=True)
class QueuedReplyRequest:
    kind: Literal["request", "pending", "open_draft"]
    id: UUID


@dataclass(frozen=True)
class ReplyRequestStatus:
    state: str
    safe_reason: str | None = None
    draft_id: UUID | None = None
    expired_before_processing: bool = False
    account_alias: str | None = None
    references: Sequence[ReplyReferenceRow] = ()


@dataclass(frozen=True)
class ReplyDeliveryStatus:
    state: EmailState | None
    account_alias: str | None = None


def has_scope(row: ReplyScopeColumns, scope: Scope) -> bool:
    return (row.actor_id, row.chat_id, row.bot_id) == (
        scope.actor,
        scope.chat,
        scope.bot,
    )


async def insert_mutation_receipt(session: AsyncSession, delivery_key: str) -> bool:
    statement = (
        insert(ReceiptRow).values(delivery_key=delivery_key).on_conflict_do_nothing()
    )
    return (
        await session.scalar(statement.returning(ReceiptRow.delivery_key)) is not None
    )


async def find_reply_policy_target(
    session: AsyncSession, scope: Scope, alias: str, enable: bool
) -> tuple[UUID, int] | None:
    row = (
        await session.execute(
            select(EmailAccountRow.id, EmailAccountRow.authorization_generation).where(
                EmailAccountRow.alias == alias
            )
        )
    ).one_or_none()
    if row is None:
        return None
    if (
        enable
        and await monitor_for_alias(session, scope.actor, scope.chat, scope.bot, alias)
        is None
    ):
        return None
    if not enable:
        grant = await _latest_reply_grant(session, scope, row.id)
        return (grant.id, grant.account_generation) if grant else None
    return row.id, row.authorization_generation


async def _latest_reply_grant(
    session: AsyncSession, scope: Scope, account_id: UUID
) -> ReplyAIGrantRow | None:
    result = await session.scalars(
        select(ReplyAIGrantRow)
        .where(
            ReplyAIGrantRow.account_id == account_id,
            ReplyAIGrantRow.actor_id == scope.actor,
            ReplyAIGrantRow.chat_id == scope.chat,
            ReplyAIGrantRow.bot_id == scope.bot,
            ReplyAIGrantRow.revoked_at.is_(None),
        )
        .order_by(ReplyAIGrantRow.activated_at.desc())
        .limit(1)
    )
    return result.one_or_none()


async def apply_reply_policy(
    session: AsyncSession,
    scope: Scope,
    delivery_key: str,
    target_id: UUID,
    generation: int,
    alias: str,
    enable: bool,
) -> bool:
    now = await database_now(session)
    if not enable:
        grant = await session.get(ReplyAIGrantRow, target_id)
        if (
            grant is None
            or not has_scope(grant, scope)
            or grant.account_generation != generation
        ):
            return False
        account = await lock_email_account(session, grant.account_id)
        await session.refresh(grant)
        if account is None or account.alias != alias or grant.revoked_at is not None:
            return False
        if not await insert_mutation_receipt(session, delivery_key):
            return False
        grant.revoked_at = now
        return True
    source = await _discovery_source(session, scope, alias)
    if (
        source is None
        or source.account_id != target_id
        or source.account_generation != generation
        or await locked_source(session, source) is None
    ):
        return False
    if not await insert_mutation_receipt(session, delivery_key):
        return False
    if await active_grant(session, source) is None:
        # Close older grants when the account's authorization generation changes.
        prior = await _latest_reply_grant(session, scope, source.account_id)
        if prior is not None:
            prior.revoked_at = now
        session.add(
            ReplyAIGrantRow(
                id=uuid4(),
                actor_id=scope.actor,
                chat_id=scope.chat,
                bot_id=scope.bot,
                account_id=target_id,
                account_generation=generation,
                mailbox="INBOX",
                activated_at=now,
            )
        )
    return True


async def _discovery_source(
    session: AsyncSession, scope: Scope, alias: str
) -> ReplyOperationRow | None:
    grant = await monitor_for_alias(session, scope.actor, scope.chat, scope.bot, alias)
    if grant is None:
        return None
    return ReplyOperationRow(
        actor_id=scope.actor,
        chat_id=scope.chat,
        bot_id=scope.bot,
        account_id=grant.email_account_id,
        account_generation=grant.account_generation,
        mailbox="INBOX",
        task_id=grant.task_id,
        monitor_grant_id=grant.id,
    )


async def queue_reply_request(
    session: AsyncSession,
    scope: Scope,
    delivery_key: str,
    kind: str,
    target: str | UUID,
    language: str | None,
    facts: tuple[str, ...],
    instructions: str,
    *,
    expected_revision: int | None,
    locale: str,
    notifications: bool,
) -> QueuedReplyRequest | None:
    existing_request = await session.scalar(
        select(ReplyOperationRow).where(ReplyOperationRow.receipt_key == delivery_key)
    )
    if existing_request is not None:
        return (
            QueuedReplyRequest("request", existing_request.id)
            if has_scope(existing_request, scope)
            else None
        )
    now = await database_now(session)
    source: ReplySourceColumns | None
    uidvalidity = uid = None
    grant_id = draft_id = None
    draft_revision = None
    if kind == "discover":
        source = await _discovery_source(session, scope, str(target))
    elif kind == "draft":
        ref = await session.get(ReplyReferenceRow, target)
        if ref is None or ref.expires_at <= now:
            return None
        source, uidvalidity, uid = ref, ref.uidvalidity, ref.uid
    else:
        draft = await session.get(ReplyDraftRow, target)
        if draft is None or draft.state != "open" or draft.expires_at <= now:
            return None
        source, uidvalidity, uid = draft, draft.uidvalidity, draft.uid
        grant_id, draft_id, draft_revision = (
            draft.reply_ai_grant_id,
            draft.id,
            draft.revision,
        )
    if (
        source is None
        or not has_scope(source, scope)
        or await locked_source(session, source, uidvalidity) is None
    ):
        return None
    if kind != "discover":
        grant = await active_grant(session, source, grant_id)
        if grant is None:
            return None
        grant_id = grant.id
        if kind == "draft":
            existing = await session.scalar(
                select(ReplyDraftRow.id).where(
                    ReplyDraftRow.reply_ai_grant_id == grant_id,
                    ReplyDraftRow.uidvalidity == uidvalidity,
                    ReplyDraftRow.uid == uid,
                    ReplyDraftRow.state == "open",
                    ReplyDraftRow.expires_at > now,
                )
            )
            if existing is not None:
                return QueuedReplyRequest("open_draft", existing)
        if draft_id is not None:
            current = await session.get(
                ReplyDraftRow,
                draft_id,
                populate_existing=True,
                with_for_update=True,
            )
            if (
                current is None
                or current.state != "open"
                or current.revision != draft_revision
                or (
                    expected_revision is not None
                    and current.revision != expected_revision
                )
                or current.expires_at <= now
            ):
                return None
        pending = await session.scalar(
            select(ReplyOperationRow.id).where(
                ReplyOperationRow.account_id == source.account_id,
                ReplyOperationRow.account_generation == source.account_generation,
                ReplyOperationRow.actor_id == scope.actor,
                ReplyOperationRow.chat_id == scope.chat,
                ReplyOperationRow.bot_id == scope.bot,
                ReplyOperationRow.uidvalidity == uidvalidity,
                ReplyOperationRow.uid == uid,
                ReplyOperationRow.state.in_(("queued", "claimed")),
            )
        )
        if pending is not None:
            return QueuedReplyRequest("pending", pending)
    if not await insert_mutation_receipt(session, delivery_key):
        existing_request = await session.scalar(
            select(ReplyOperationRow).where(
                ReplyOperationRow.receipt_key == delivery_key
            )
        )
        return (
            QueuedReplyRequest("request", existing_request.id)
            if existing_request and has_scope(existing_request, scope)
            else None
        )
    operation = ReplyOperationRow(
        **source_columns(source),
        id=uuid4(),
        receipt_key=delivery_key,
        kind=kind,
        state="queued",
        created_at=now,
        eligible_until=now + timedelta(minutes=5),
        reply_ai_grant_id=grant_id,
        uidvalidity=uidvalidity,
        uid=uid,
        draft_id=draft_id,
        draft_revision=draft_revision,
    )
    session.add(operation)
    await session.flush()
    if kind != "discover":
        session.add(
            ReplyOperationInputRow(
                operation_id=operation.id,
                language=language,
                facts=list(facts),
                instructions=instructions,
            )
        )
    if notifications:
        register_result_notification(
            session, scope, "reply_operation", operation.id, locale, now
        )
    return QueuedReplyRequest("request", operation.id)


async def read_reply_request_status(
    session: AsyncSession, scope: Scope, request_id: UUID, discovery: bool
) -> ReplyRequestStatus | None:
    row = await session.get(ReplyOperationRow, request_id)
    now = await database_now(session)
    if (
        row is None
        or not has_scope(row, scope)
        or (row.kind == "discover") != discovery
        or await locked_source(session, row, row.uidvalidity) is None
        or (
            not discovery
            and await active_grant(session, row, row.reply_ai_grant_id) is None
        )
    ):
        return None
    if row.state in {"queued", "claimed"} and row.eligible_until <= now:
        return ReplyRequestStatus(row.state, expired_before_processing=True)
    if row.state != "completed":
        return ReplyRequestStatus(row.state, safe_reason=row.safe_reason)
    if not discovery:
        return ReplyRequestStatus(row.state, draft_id=row.draft_id)
    refs = (
        await session.scalars(
            select(ReplyReferenceRow)
            .where(
                ReplyReferenceRow.operation_id == row.id,
                ReplyReferenceRow.expires_at > now,
            )
            .order_by(ReplyReferenceRow.uid.desc())
        )
    ).all()
    account = await session.scalar(
        select(EmailAccountRow.alias).where(EmailAccountRow.id == row.account_id)
    )
    return ReplyRequestStatus(row.state, account_alias=account, references=refs)


async def load_reply_draft(
    session: AsyncSession,
    scope: Scope,
    draft_id: UUID,
    *,
    expected_revision: int | None,
) -> tuple[ReplyDraftRow, ReplyDraftPayloadRow | None, UUID | None] | None:
    draft = await session.get(ReplyDraftRow, draft_id)
    now = await database_now(session)
    if draft is None or not has_scope(draft, scope):
        return None
    if draft.state == "queued" and expected_revision is None:
        job = await session.scalar(
            select(OutboundJobRow.id).where(OutboundJobRow.reply_draft_id == draft.id)
        )
        return draft, None, job
    if (
        draft.state != "open"
        or draft.expires_at <= now
        or await locked_source(session, draft, draft.uidvalidity) is None
        or await active_grant(session, draft, draft.reply_ai_grant_id) is None
    ):
        return None
    await session.refresh(draft, with_for_update=True)
    if (
        draft.state != "open"
        or draft.expires_at <= now
        or (expected_revision is not None and draft.revision != expected_revision)
    ):
        return None
    payload = await session.get(ReplyDraftPayloadRow, draft_id)
    return draft, payload, None


async def lock_reply_draft_for_change(
    session: AsyncSession,
    scope: Scope,
    draft_id: UUID,
    draft_revision: int,
    *,
    require_authorization: bool,
) -> tuple[ReplyDraftRow, ReplyDraftPayloadRow, datetime] | None:
    draft = await session.get(ReplyDraftRow, draft_id)
    if draft is None or not has_scope(draft, scope):
        return None
    if require_authorization and (
        await locked_source(session, draft, draft.uidvalidity) is None
        or await active_grant(session, draft, draft.reply_ai_grant_id) is None
    ):
        return None
    await session.refresh(draft, with_for_update=True)
    now = await database_now(session)
    if (
        draft.state != "open"
        or draft.expires_at <= now
        or draft.revision != draft_revision
    ):
        return None
    payload = await session.get(ReplyDraftPayloadRow, draft_id)
    if payload is None:
        return None
    return draft, payload, now


async def apply_locked_draft_change(
    session: AsyncSession,
    delivery_key: str,
    draft: ReplyDraftRow,
    payload: ReplyDraftPayloadRow,
    body: str | None,
    now: datetime,
) -> bool:
    if not await insert_mutation_receipt(session, delivery_key):
        return False
    await clear_feedback_comment(session, draft.id, draft.revision)
    draft.updated_at = now
    if body is None:
        draft.state = "discarded"
        await session.execute(
            delete(ReplyDraftPayloadRow).where(
                ReplyDraftPayloadRow.draft_id == draft.id
            )
        )
        return True
    payload.body = body
    payload.courtesy_spans = None
    draft.revision += 1
    draft.expires_at = now + timedelta(days=7)
    return True


async def find_discardable_revision(
    session: AsyncSession, scope: Scope, draft_id: UUID
) -> int | None:
    now = await database_now(session)
    return (
        await session.scalars(
            select(ReplyDraftRow.revision).where(
                ReplyDraftRow.id == draft_id,
                ReplyDraftRow.actor_id == scope.actor,
                ReplyDraftRow.chat_id == scope.chat,
                ReplyDraftRow.bot_id == scope.bot,
                ReplyDraftRow.state == "open",
                ReplyDraftRow.expires_at > now,
            )
        )
    ).one_or_none()


async def resolve_result_draft_revision(
    session: AsyncSession, scope: Scope, operation_id: UUID
) -> tuple[UUID, int] | None:
    operation = await session.get(ReplyOperationRow, operation_id)
    if (
        operation is None
        or not has_scope(operation, scope)
        or operation.draft_id is None
    ):
        return None
    if operation.state == "completed":
        revision = operation.result_draft_revision
    elif operation.state in {"failed", "expired"}:
        revision = operation.draft_revision
    else:
        return None
    return (operation.draft_id, revision) if revision else None


async def list_open_draft_candidates(
    session: AsyncSession,
    scope: Scope,
    alias: str | None,
    focus_kind: str | None,
    focus_id: UUID | None,
) -> tuple[bool, Sequence[tuple[UUID, int, UUID]]]:
    query = select(
        ReplyDraftRow.id, ReplyDraftRow.revision, ReplyDraftRow.account_id
    ).where(
        ReplyDraftRow.actor_id == scope.actor,
        ReplyDraftRow.chat_id == scope.chat,
        ReplyDraftRow.bot_id == scope.bot,
        ReplyDraftRow.state == "open",
        ReplyDraftRow.expires_at > await database_now(session),
    )
    account_selected = alias is not None
    if alias is not None:
        query = query.join(
            EmailAccountRow, EmailAccountRow.id == ReplyDraftRow.account_id
        ).where(EmailAccountRow.alias == alias)
    elif focus_id is not None and focus_kind in {"draft", "operation"}:
        source = (
            await session.get(ReplyDraftRow, focus_id)
            if focus_kind == "draft"
            else await session.get(ReplyOperationRow, focus_id)
        )
        if source is not None and has_scope(source, scope):
            query = query.where(ReplyDraftRow.account_id == source.account_id)
            account_selected = True
    candidates = await session.execute(
        query.order_by(ReplyDraftRow.updated_at.desc(), ReplyDraftRow.id).limit(30)
    )
    return account_selected, candidates.tuples().all()


async def load_draft_delivery_status(
    session: AsyncSession, scope: Scope, draft_id: UUID, draft_revision: int
) -> ReplyDeliveryStatus | None:
    job_id = await session.scalar(
        select(OutboundJobRow.id)
        .join(ReplyDraftRow, ReplyDraftRow.id == OutboundJobRow.reply_draft_id)
        .where(
            ReplyDraftRow.id == draft_id,
            ReplyDraftRow.revision == draft_revision,
            OutboundJobRow.actor_id == scope.actor,
            OutboundJobRow.chat_id == scope.chat,
            OutboundJobRow.bot_id == scope.bot,
        )
    )
    if job_id is None:
        return None
    return await load_reply_delivery_status(session, scope, job_id)


async def reply_source_is_authorized(
    session: AsyncSession,
    row: ReplySourceColumns,
    scope: Scope,
    uidvalidity: int | None,
    grant_id: UUID | None = None,
) -> bool:
    return (
        has_scope(row, scope)
        and await locked_source(session, row, uidvalidity) is not None
        and (grant_id is None or await active_grant(session, row, grant_id) is not None)
    )


async def load_reply_delivery_status(
    session: AsyncSession, scope: Scope, job_id: UUID
) -> ReplyDeliveryStatus | None:
    job = (
        await session.execute(
            select(
                OutboundJobRow.reply_draft_id,
                OutboundJobRow.state,
            ).where(
                OutboundJobRow.id == job_id,
                OutboundJobRow.actor_id == scope.actor,
                OutboundJobRow.chat_id == scope.chat,
                OutboundJobRow.bot_id == scope.bot,
            )
        )
    ).one_or_none()
    if job is None or job.reply_draft_id is None:
        return None
    draft = await session.get(ReplyDraftRow, job.reply_draft_id)
    if (
        draft is None
        or not await reply_source_is_authorized(
            session, draft, scope, draft.uidvalidity, draft.reply_ai_grant_id
        )
        or await load_enabled_sender(session, account_id=draft.account_id) is None
    ):
        return ReplyDeliveryStatus(state=None)
    state = EmailState(job.state)
    alias = await session.scalar(
        select(EmailAccountRow.alias).where(EmailAccountRow.id == draft.account_id)
    )
    return ReplyDeliveryStatus(state=state, account_alias=alias)
