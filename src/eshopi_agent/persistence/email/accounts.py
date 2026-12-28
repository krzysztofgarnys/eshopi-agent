"""Operator transactions for account provisioning, credentials, and enabled state."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.persistence.database import PostgresStore
from eshopi_agent.persistence.email.account_models import (
    CredentialRow,
    EmailAccountRow,
    SmtpProfileRow,
    email_account_target_filter,
)
from eshopi_agent.persistence.email.credentials import (
    save_bound_password,
    verify_credential_key,
)
from eshopi_agent.shared.email_accounts import (
    IMAP_INTEGRATION,
    SHARED_REPLACEMENT,
    AccountConfig,
)
from eshopi_agent.worker.credential_crypto import (
    Binding,
    CredentialCipher,
    CredentialError,
)


@dataclass(frozen=True)
class PasswordTarget:
    binding: Binding
    revision: int | None
    shared: bool = False


class PostgresEmailAccounts(PostgresStore):
    async def provision(
        self, account: AccountConfig, password: str, cipher: CredentialCipher
    ) -> bool:
        async with self._session.begin() as session:
            await verify_credential_key(session, cipher, initialize=True)
            account_id = await session.scalar(
                insert(EmailAccountRow)
                .values(
                    id=uuid4(),
                    alias=account.alias,
                    host=account.host,
                    port=account.port,
                    login=account.login,
                    enabled=True,
                    authorization_generation=1,
                )
                .on_conflict_do_nothing()
                .returning(EmailAccountRow.id)
            )
            if account_id is None:
                return False
            if not await save_bound_password(
                session,
                cipher,
                Binding(IMAP_INTEGRATION, account_id, account.host, account.port),
                password,
            ):
                raise CredentialError("credential_conflict")
            return True

    async def password_target(self, target: str) -> PasswordTarget | None:
        async with self._session() as session:
            row = (
                await session.execute(
                    select(
                        EmailAccountRow.id,
                        EmailAccountRow.host,
                        EmailAccountRow.port,
                        CredentialRow.revision,
                    )
                    .outerjoin(
                        CredentialRow,
                        (CredentialRow.account_id == EmailAccountRow.id)
                        & (CredentialRow.integration == IMAP_INTEGRATION),
                    )
                    .where(email_account_target_filter(target))
                )
            ).one_or_none()
            if row is None:
                return None
            return PasswordTarget(
                Binding(IMAP_INTEGRATION, row.id, row.host, row.port),
                row.revision,
                await _account_uses_shared_smtp_password(session, row.id),
            )

    async def set_password(
        self,
        target: PasswordTarget,
        login: str,
        password: str,
        cipher: CredentialCipher,
    ) -> bool:
        binding = target.binding
        if binding.integration != IMAP_INTEGRATION:
            return False
        async with self._session.begin() as session:
            current = await session.get(
                EmailAccountRow, binding.account_id, with_for_update=True
            )
            if current is None or (current.host, current.port, current.login) != (
                binding.host,
                binding.port,
                login,
            ):
                return False
            if await _account_uses_shared_smtp_password(session, binding.account_id):
                raise CredentialError(SHARED_REPLACEMENT)
            return await save_bound_password(
                session, cipher, binding, password, expected_revision=target.revision
            )

    async def set_enabled(self, target: str, enabled: bool) -> bool:
        async with self._session.begin() as session:
            account = await session.scalar(
                select(EmailAccountRow)
                .where(email_account_target_filter(target))
                .with_for_update()
            )
            if account is None:
                return False
            if account.enabled != enabled:
                account.enabled = enabled
                account.authorization_generation += 1
            return True


async def _account_uses_shared_smtp_password(
    session: AsyncSession, account_id: UUID
) -> bool:
    # Legacy credential import runs before cutover, when SMTP profiles do not exist.
    if await session.scalar(select(func.to_regclass("email_smtp_profiles"))) is None:
        return False
    mode = await session.scalar(
        select(SmtpProfileRow.credential_mode).where(
            SmtpProfileRow.account_id == account_id
        )
    )
    return mode == "shared"
