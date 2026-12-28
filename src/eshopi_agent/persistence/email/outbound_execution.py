"""Fenced PostgreSQL transitions for approved outbound jobs."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.persistence.database import PostgresStore, database_now
from eshopi_agent.persistence.email.account_models import (
    CredentialRow,
    LockedEmailAccount,
    SmtpProfileRow,
    lock_email_account,
)
from eshopi_agent.persistence.email.credentials import (
    load_credential_record,
    verify_credential_key,
)
from eshopi_agent.persistence.email.outbound_models import (
    OutboundAttemptRow,
    OutboundJobRow,
    OutboundPayloadRow,
)
from eshopi_agent.persistence.email.reply_authorization import (
    active_grant,
    locked_source,
)
from eshopi_agent.persistence.email.reply_models import ReplyDraftRow
from eshopi_agent.persistence.email.sender import load_smtp_profile_for_job
from eshopi_agent.shared.email_accounts import SmtpEndpoint
from eshopi_agent.shared.email_message import ReplyThread
from eshopi_agent.shared.outbound_email import (
    CONNECTION_FAILURES,
    SAFE_REASONS,
    EmailState,
    MessageContent,
)
from eshopi_agent.shared.tasks import StoreUnavailable
from eshopi_agent.worker.credential_crypto import (
    Binding,
    CredentialCipher,
    CredentialError,
)

BATCH_SIZE = 50
LEASE = timedelta(seconds=45)


@dataclass(frozen=True)
class OutboundClaim:
    id: UUID
    account_id: UUID
    actor: int
    bot: int
    token: UUID


@dataclass(frozen=True)
class SubmissionInput:
    endpoint: SmtpEndpoint
    password: str = field(repr=False)
    from_address: str = field(repr=False)
    content: MessageContent = field(repr=False)


async def _load_claimed_submission_attempt(
    session: AsyncSession, job: OutboundJobRow
) -> OutboundAttemptRow:
    return (
        await session.scalars(
            select(OutboundAttemptRow).where(
                OutboundAttemptRow.job_id == job.id,
                OutboundAttemptRow.claim_token == job.claim_token,
            )
        )
    ).one()


async def _settle_job_and_purge_payload(
    session: AsyncSession,
    job: OutboundJobRow,
    state: EmailState,
    reason: str | None,
    now: datetime,
) -> None:
    if job.claim_token is not None:
        attempt = await _load_claimed_submission_attempt(session, job)
        attempt.phase = "settled"
        attempt.finished_at = now
        attempt.safe_reason = reason
    job.state = state
    job.safe_reason = reason
    job.updated_at = now
    job.settled_at = now
    job.claim_token = None
    job.lease_until = None
    await session.execute(
        delete(OutboundPayloadRow).where(OutboundPayloadRow.job_id == job.id)
    )


async def _lock_job_for_claim(
    session: AsyncSession, claim: OutboundClaim
) -> OutboundJobRow | None:
    return (
        await session.scalars(
            select(OutboundJobRow)
            .where(
                OutboundJobRow.id == claim.id,
                OutboundJobRow.account_id == claim.account_id,
                OutboundJobRow.actor_id == claim.actor,
                OutboundJobRow.bot_id == claim.bot,
                OutboundJobRow.claim_token == claim.token,
            )
            .with_for_update()
        )
    ).one_or_none()


async def _load_authorized_submission_source(
    session: AsyncSession,
    account: LockedEmailAccount | None,
    job: OutboundJobRow,
) -> tuple[SmtpProfileRow, CredentialRow, OutboundPayloadRow] | None:
    if (
        account is None
        or not account.enabled
        or account.authorization_generation != job.account_generation
    ):
        return None
    profile = await load_smtp_profile_for_job(
        session, job.account_id, job.profile_revision, job.credential_revision
    )
    if profile is None:
        return None
    credential = await load_credential_record(session, "smtp", job.account_id)
    payload = await session.get(OutboundPayloadRow, job.id)
    if (
        credential is None
        or credential.revision != job.credential_revision
        or payload is None
        or payload.from_address != profile.from_address
    ):
        return None
    return profile, credential, payload


async def _lock_delivery_account(
    session: AsyncSession, claim: OutboundClaim
) -> LockedEmailAccount | None:
    linked_id = await session.scalar(
        select(OutboundJobRow.reply_draft_id).where(OutboundJobRow.id == claim.id)
    )
    if linked_id is None:
        return await lock_email_account(session, claim.account_id)
    draft = await session.get(ReplyDraftRow, linked_id)
    if (
        draft is None
        or draft.state != "queued"
        or (draft.account_id, draft.actor_id, draft.bot_id)
        != (claim.account_id, claim.actor, claim.bot)
    ):
        return None
    account = await locked_source(session, draft, draft.uidvalidity)
    if (
        account is None
        or await active_grant(session, draft, draft.reply_ai_grant_id) is None
    ):
        return None
    return account


class PostgresOutboundWorker(PostgresStore):
    async def recover(self) -> int:
        """Recover expired work without replaying an unverified submission."""
        try:
            async with self._session.begin() as session:
                now = await database_now(session)
                expired_live = (
                    await session.scalars(
                        select(OutboundJobRow)
                        .where(
                            OutboundJobRow.state.in_(
                                (EmailState.CLAIMED, EmailState.PERMITTED)
                            ),
                            OutboundJobRow.lease_until <= now,
                        )
                        .order_by(OutboundJobRow.lease_until, OutboundJobRow.id)
                        .limit(BATCH_SIZE)
                        .with_for_update(skip_locked=True)
                    )
                ).all()
                remaining = BATCH_SIZE - len(expired_live)
                expired_before_permit = (
                    await session.scalars(
                        select(OutboundJobRow)
                        .where(
                            OutboundJobRow.state.in_(
                                (EmailState.QUEUED, EmailState.CLAIMED)
                            ),
                            OutboundJobRow.eligible_until <= now,
                            or_(
                                OutboundJobRow.state == EmailState.QUEUED,
                                OutboundJobRow.lease_until > now,
                            ),
                        )
                        .order_by(OutboundJobRow.eligible_until, OutboundJobRow.id)
                        .limit(remaining)
                        .with_for_update(skip_locked=True)
                    )
                ).all()
                jobs = (*expired_live, *expired_before_permit)
                for job in jobs:
                    if (
                        job.state == EmailState.PERMITTED
                        and job.lease_until
                        and job.lease_until <= now
                    ):
                        await _settle_job_and_purge_payload(
                            session,
                            job,
                            EmailState.UNCERTAIN,
                            "acknowledgement_unverified",
                            now,
                        )
                    elif (
                        job.state == EmailState.CLAIMED
                        and job.lease_until
                        and job.lease_until <= now
                    ):
                        if job.eligible_until <= now:
                            await _settle_job_and_purge_payload(
                                session, job, EmailState.EXPIRED, "expired", now
                            )
                        else:
                            attempt = await _load_claimed_submission_attempt(
                                session, job
                            )
                            attempt.phase = "interrupted"
                            attempt.finished_at = now
                            attempt.safe_reason = "transport_interrupted"
                            job.state = EmailState.QUEUED
                            job.updated_at = now
                            job.claim_token = None
                            job.lease_until = None
                    elif (
                        job.state in (EmailState.QUEUED, EmailState.CLAIMED)
                        and job.eligible_until <= now
                    ):
                        await _settle_job_and_purge_payload(
                            session, job, EmailState.EXPIRED, "expired", now
                        )
                return len(jobs)
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def claim(self, actor: int, bot: int) -> OutboundClaim | None:
        """Lease one eligible job and create its fenced submission attempt."""
        try:
            async with self._session.begin() as session:
                now = await database_now(session)
                job = await session.scalar(
                    select(OutboundJobRow)
                    .where(
                        OutboundJobRow.state == EmailState.QUEUED,
                        OutboundJobRow.eligible_until > now,
                    )
                    .order_by(OutboundJobRow.eligible_until, OutboundJobRow.id)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
                if job is None:
                    return None
                if (job.actor_id, job.bot_id) != (actor, bot):
                    await _settle_job_and_purge_payload(
                        session, job, EmailState.REVOKED, "authorization_changed", now
                    )
                    return None
                number = await session.scalar(
                    select(func.max(OutboundAttemptRow.attempt_number)).where(
                        OutboundAttemptRow.job_id == job.id
                    )
                )
                token = uuid4()
                job.state = EmailState.CLAIMED
                job.claim_token = token
                job.lease_until = now + LEASE
                job.updated_at = now
                session.add(
                    OutboundAttemptRow(
                        job_id=job.id,
                        attempt_number=(number or 0) + 1,
                        claim_token=token,
                        phase="claimed",
                        started_at=now,
                    )
                )
                claim = OutboundClaim(job.id, job.account_id, actor, bot, token)
            return claim
        except SQLAlchemyError:
            # Unknown claims age out without starting a transport.
            raise StoreUnavailable from None

    async def prepare(
        self,
        claim: OutboundClaim,
        cipher: CredentialCipher | None,
    ) -> SubmissionInput | None:
        """Load the authorized submission inputs for the current claim."""
        try:
            async with self._session.begin() as session:
                account = await _lock_delivery_account(session, claim)
                job = await _lock_job_for_claim(session, claim)
                now = await database_now(session)
                if (
                    job is None
                    or job.state != EmailState.CLAIMED
                    or not job.lease_until
                    or job.lease_until <= now
                ):
                    return None
                if job.eligible_until <= now:
                    await _settle_job_and_purge_payload(
                        session, job, EmailState.EXPIRED, "expired", now
                    )
                    return None
                sender = await _load_authorized_submission_source(session, account, job)
                if sender is None:
                    await _settle_job_and_purge_payload(
                        session, job, EmailState.REVOKED, "authorization_changed", now
                    )
                    return None
                profile, credential, payload = sender
                try:
                    if cipher is None:
                        raise CredentialError("invalid_key")
                    await verify_credential_key(session, cipher)
                    password = cipher.decrypt(
                        Binding("smtp", job.account_id, profile.host, profile.port),
                        credential.envelope_version,
                        credential.revision,
                        credential.ciphertext,
                    )
                    thread = None
                    if job.reply_draft_id is not None:
                        if payload.in_reply_to is None or payload.references is None:
                            raise ValueError("Missing reply thread")
                        thread = ReplyThread(
                            payload.in_reply_to, tuple(payload.references)
                        )
                    elif (
                        payload.in_reply_to is not None
                        or payload.references is not None
                    ):
                        raise ValueError("Unexpected reply thread")
                    content = MessageContent(
                        recipients=tuple(payload.recipients),
                        subject=payload.subject,
                        body=payload.body,
                        thread=thread,
                    )
                except (CredentialError, ValueError):
                    await _settle_job_and_purge_payload(
                        session, job, EmailState.FAILED, "connection_failed", now
                    )
                    return None
                return SubmissionInput(
                    SmtpEndpoint(
                        profile.host, profile.port, profile.tls_mode, profile.login
                    ),
                    password,
                    payload.from_address,
                    content,
                )
        except SQLAlchemyError:
            raise StoreUnavailable from None

    async def permit(self, claim: OutboundClaim) -> bool:
        """Durably record and verify permission to submit SMTP DATA."""
        try:
            async with self._session.begin() as session:
                account = await _lock_delivery_account(session, claim)
                job = await _lock_job_for_claim(session, claim)
                now = await database_now(session)
                if (
                    job is None
                    or job.state != EmailState.CLAIMED
                    or not job.lease_until
                    or job.lease_until <= now
                ):
                    return False
                if job.eligible_until <= now:
                    await _settle_job_and_purge_payload(
                        session, job, EmailState.EXPIRED, "expired", now
                    )
                    return False
                if (
                    await _load_authorized_submission_source(session, account, job)
                    is None
                ):
                    await _settle_job_and_purge_payload(
                        session, job, EmailState.REVOKED, "authorization_changed", now
                    )
                    return False
                attempt = await _load_claimed_submission_attempt(session, job)
                attempt.phase = "permitted"
                attempt.data_permitted_at = now
                job.state = EmailState.PERMITTED
                job.updated_at = now
        except SQLAlchemyError:
            # Only the original live child can use a permit proven by the same fence.
            pass
        try:
            async with self._session.begin() as session:
                account = await _lock_delivery_account(session, claim)
                job = await _lock_job_for_claim(session, claim)
                now = await database_now(session)
                if (
                    job is None
                    or job.state != EmailState.PERMITTED
                    or not job.lease_until
                    or min(job.eligible_until, job.lease_until) <= now
                    or await _load_authorized_submission_source(session, account, job)
                    is None
                ):
                    return False
                return (
                    await _load_claimed_submission_attempt(session, job)
                ).data_permitted_at is not None
        except SQLAlchemyError:
            return False

    async def finish(
        self, claim: OutboundClaim, result: str, *, permitted: bool
    ) -> bool:
        """Settle the fenced outcome and purge the terminal payload."""
        expected = EmailState.PERMITTED if permitted else EmailState.CLAIMED
        state = EmailState.FAILED
        if permitted:
            if result == "accepted":
                state = EmailState.ACCEPTED
            elif result != "smtp_rejected":
                state, result = EmailState.UNCERTAIN, "acknowledgement_unverified"
        elif result not in {
            *CONNECTION_FAILURES,
            "envelope_rejected",
            "transport_interrupted",
        }:
            result = "transport_interrupted"
        reason = result if result in SAFE_REASONS else None
        try:
            async with self._session.begin() as session:
                job = await _lock_job_for_claim(session, claim)
                now = await database_now(session)
                if (
                    job is None
                    or job.state != expected
                    or not job.lease_until
                    or job.lease_until <= now
                ):
                    return False
                await _settle_job_and_purge_payload(session, job, state, reason, now)
            return True
        except SQLAlchemyError:
            try:
                async with self._session() as session:
                    return (
                        await session.scalar(
                            select(OutboundJobRow.id)
                            .join(
                                OutboundAttemptRow,
                                OutboundAttemptRow.job_id == OutboundJobRow.id,
                            )
                            .where(
                                OutboundJobRow.id == claim.id,
                                OutboundJobRow.state == state,
                                OutboundAttemptRow.claim_token == claim.token,
                                OutboundAttemptRow.phase == "settled",
                                OutboundAttemptRow.safe_reason.is_not_distinct_from(
                                    reason
                                ),
                            )
                        )
                    ) is not None
            except SQLAlchemyError:
                return False
