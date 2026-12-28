"""Operator transactions for SMTP profiles and endpoint-bound credentials."""

from dataclasses import dataclass, field, replace
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.persistence.database import PostgresStore
from eshopi_agent.persistence.email.account_models import (
    CredentialRow,
    EmailAccountRow,
    SmtpProfileRow,
    email_account_target_filter,
)
from eshopi_agent.persistence.email.credentials import (
    read_bound_password,
    save_bound_password,
)
from eshopi_agent.shared.email_accounts import SmtpEndpoint
from eshopi_agent.worker.credential_crypto import (
    Binding,
    CredentialCipher,
    CredentialError,
)


@dataclass(frozen=True)
class SmtpSettings:
    endpoint: SmtpEndpoint
    from_address: str
    credential_mode: str
    enabled: bool


@dataclass(frozen=True)
class SmtpSnapshot:
    account_id: UUID
    generation: int
    enabled: bool
    imap_binding: Binding
    imap_login: str = field(repr=False)
    imap_revision: int | None
    smtp_revision: int | None
    profile_revision: int | None
    settings: SmtpSettings | None

    @property
    def smtp_binding(self) -> Binding | None:
        if self.settings is None:
            return None
        endpoint = self.settings.endpoint
        return Binding("smtp", self.account_id, endpoint.host, endpoint.port)


async def _lock_smtp_profile_snapshot(
    session: AsyncSession, target: str
) -> tuple[SmtpSnapshot, SmtpProfileRow | None] | None:
    account = await session.scalar(
        select(EmailAccountRow)
        .where(email_account_target_filter(target))
        .with_for_update()
    )
    if account is None:
        return None
    profile = await session.get(SmtpProfileRow, account.id)
    revisions = dict(
        (
            await session.execute(
                select(CredentialRow.integration, CredentialRow.revision).where(
                    CredentialRow.account_id == account.id
                )
            )
        )
        .tuples()
        .all()
    )
    settings = None
    if profile is not None:
        if profile.credential_revision != revisions.get("smtp"):
            raise CredentialError("invalid_credential")
        settings = SmtpSettings(
            SmtpEndpoint(profile.host, profile.port, profile.tls_mode, profile.login),
            profile.from_address,
            profile.credential_mode,
            profile.enabled,
        )
    return SmtpSnapshot(
        account.id,
        account.authorization_generation,
        account.enabled,
        Binding("imap", account.id, account.host, account.port),
        account.login,
        revisions.get("imap"),
        revisions.get("smtp"),
        profile.revision if profile is not None else None,
        settings,
    ), profile


async def _lock_matching_smtp_profile(
    session: AsyncSession, expected: SmtpSnapshot, *, check_imap: bool
) -> SmtpProfileRow | None:
    current = await _lock_smtp_profile_snapshot(session, str(expected.account_id))
    if current is None:
        raise CredentialError("credential_conflict")
    actual, profile = current
    if not check_imap:
        expected = replace(expected, imap_revision=actual.imap_revision)
    if actual != expected:
        raise CredentialError("credential_conflict")
    return profile


class PostgresSmtpProfiles(PostgresStore):
    async def snapshot(self, target: str) -> SmtpSnapshot | None:
        async with self._session.begin() as session:
            result = await _lock_smtp_profile_snapshot(session, target)
            return result[0] if result is not None else None

    async def password(
        self, expected: SmtpSnapshot, binding: Binding, cipher: CredentialCipher
    ) -> str:
        if binding not in (expected.imap_binding, expected.smtp_binding):
            raise CredentialError("invalid_credential")
        async with self._session.begin() as session:
            await _lock_matching_smtp_profile(
                session, expected, check_imap=binding.integration == "imap"
            )
            return await read_bound_password(session, cipher, binding)

    async def save(
        self,
        expected: SmtpSnapshot,
        settings: SmtpSettings,
        password: str,
        cipher: CredentialCipher,
        *,
        replace_shared: bool = False,
    ) -> None:
        endpoint = settings.endpoint
        binding = Binding("smtp", expected.account_id, endpoint.host, endpoint.port)
        async with self._session.begin() as session:
            profile = await _lock_matching_smtp_profile(
                session, expected, check_imap=settings.credential_mode == "shared"
            )
            if settings.credential_mode == "shared":
                if (
                    endpoint.login != expected.imap_login
                    or expected.imap_revision is None
                ):
                    raise CredentialError("invalid_credential")
                if replace_shared:
                    if (
                        expected.settings is None
                        or expected.settings.credential_mode != "shared"
                        or settings != expected.settings
                        or not await save_bound_password(
                            session,
                            cipher,
                            expected.imap_binding,
                            password,
                            expected_revision=expected.imap_revision,
                        )
                    ):
                        raise CredentialError("credential_conflict")
                elif (
                    await read_bound_password(session, cipher, expected.imap_binding)
                    != password
                ):
                    raise CredentialError("credential_conflict")
            elif replace_shared:
                raise CredentialError("credential_conflict")
            if not await save_bound_password(
                session,
                cipher,
                binding,
                password,
                expected_revision=expected.smtp_revision,
                previous_binding=expected.smtp_binding,
            ):
                raise CredentialError("credential_conflict")
            if profile is None:
                profile = SmtpProfileRow(account_id=expected.account_id)
                session.add(profile)
            profile.host = endpoint.host
            profile.port = endpoint.port
            profile.login = endpoint.login
            profile.tls_mode = endpoint.tls_mode
            profile.from_address = settings.from_address
            profile.credential_mode = settings.credential_mode
            profile.enabled = settings.enabled
            profile.revision = (expected.profile_revision or 0) + 1
            profile.credential_revision = (expected.smtp_revision or 0) + 1

    async def disable(self, target: str) -> None:
        async with self._session.begin() as session:
            account = await session.scalar(
                select(EmailAccountRow)
                .where(email_account_target_filter(target))
                .with_for_update()
            )
            if account is None:
                raise CredentialError("missing_account")
            profile = await session.get(SmtpProfileRow, account.id)
            if profile is None:
                raise CredentialError("missing_smtp_profile")
            if profile.enabled:
                profile.enabled = False
                profile.revision += 1
