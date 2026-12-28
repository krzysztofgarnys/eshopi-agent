"""Account, credential, and SMTP profile mappings and the scoped account lock."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ColumnElement,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from eshopi_agent.persistence.base import Base
from eshopi_agent.shared.tasks import (
    EmailTarget,
)


class EmailAccountRow(Base):
    __tablename__ = "email_accounts"
    __table_args__ = (
        UniqueConstraint("host", "port", "login", name="uq_email_account_address"),
        CheckConstraint(
            "port BETWEEN 1 AND 65535 AND authorization_generation > 0",
            name="ck_email_account_identity",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    alias: Mapped[str] = mapped_column(String(32), unique=True)
    host: Mapped[str] = mapped_column(String(253))
    port: Mapped[int] = mapped_column(Integer)
    login: Mapped[str] = mapped_column(String(254))
    enabled: Mapped[bool]
    authorization_generation: Mapped[int] = mapped_column(BigInteger)

    def target(self, reset: int | None = None) -> EmailTarget:
        return EmailTarget(self.id, self.alias, self.authorization_generation, reset)


@dataclass(frozen=True)
class LockedEmailAccount:
    id: UUID
    alias: str
    enabled: bool
    authorization_generation: int


async def lock_email_account(
    session: AsyncSession, account_id: UUID
) -> LockedEmailAccount | None:
    result = await session.execute(
        text(
            "SELECT alias, enabled, authorization_generation FROM lock_email_account(:id)"
        ),
        {"id": account_id},
    )
    row = result.one_or_none()
    if row is None:
        return None
    return LockedEmailAccount(
        account_id, str(row.alias), bool(row.enabled), int(row.authorization_generation)
    )


class CredentialRow(Base):
    __tablename__ = "credential_records"

    integration: Mapped[str] = mapped_column(String(32), primary_key=True)
    account_id: Mapped[UUID] = mapped_column(
        ForeignKey("email_accounts.id"), primary_key=True
    )
    envelope_version: Mapped[int]
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    revision: Mapped[int] = mapped_column(BigInteger)


class CredentialKeyCheckRow(Base):
    __tablename__ = "credential_key_checks"

    id: Mapped[int] = mapped_column(primary_key=True)
    encryption_key_check: Mapped[bytes] = mapped_column(LargeBinary)
    deployment_challenge: Mapped[UUID]


class SmtpProfileRow(Base):
    __tablename__ = "email_smtp_profiles"

    account_id: Mapped[UUID] = mapped_column(
        ForeignKey("email_accounts.id"), primary_key=True
    )
    host: Mapped[str] = mapped_column(String(253))
    port: Mapped[int]
    tls_mode: Mapped[str] = mapped_column(String(12))
    from_address: Mapped[str] = mapped_column(String(254))
    login: Mapped[str] = mapped_column(String(254))
    credential_mode: Mapped[str] = mapped_column(String(8))
    enabled: Mapped[bool]
    revision: Mapped[int] = mapped_column(BigInteger)
    credential_revision: Mapped[int] = mapped_column(BigInteger)


def email_account_target_filter(target: str) -> ColumnElement[bool]:
    try:
        return EmailAccountRow.id == UUID(target)
    except ValueError:
        return EmailAccountRow.alias == target.strip().lower()
