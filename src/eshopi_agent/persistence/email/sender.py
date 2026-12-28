"""Read sender metadata using the caller's Bot or Worker scope."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.persistence.email.account_models import (
    EmailAccountRow,
    SmtpProfileRow,
)
from eshopi_agent.shared.outbound_email import SenderIdentity


async def load_enabled_sender(
    session: AsyncSession, *, alias: str | None = None, account_id: UUID | None = None
) -> SenderIdentity | None:
    statement = (
        select(
            EmailAccountRow.id,
            EmailAccountRow.alias,
            EmailAccountRow.authorization_generation,
            SmtpProfileRow.from_address,
            SmtpProfileRow.revision,
            SmtpProfileRow.credential_revision,
        )
        .join(SmtpProfileRow, SmtpProfileRow.account_id == EmailAccountRow.id)
        .where(
            EmailAccountRow.enabled,
            SmtpProfileRow.enabled,
        )
    )
    if alias is not None:
        statement = statement.where(EmailAccountRow.alias == alias)
    if account_id is not None:
        statement = statement.where(EmailAccountRow.id == account_id)
    row = (await session.execute(statement)).one_or_none()
    if row is None:
        return None
    return SenderIdentity(
        account_id=row.id,
        alias=row.alias,
        from_address=row.from_address,
        authorization_generation=row.authorization_generation,
        profile_revision=row.revision,
        credential_revision=row.credential_revision,
    )


async def load_smtp_profile_for_job(
    session: AsyncSession,
    account_id: UUID,
    profile_revision: int,
    credential_revision: int,
) -> SmtpProfileRow | None:
    """Check the approved profile revisions under the caller's account lock."""
    profile = await session.get(SmtpProfileRow, account_id)
    if (
        profile is None
        or not profile.enabled
        or profile.revision != profile_revision
        or profile.credential_revision != credential_revision
    ):
        return None
    return profile
