"""Operator-only provisioning and verification for IMAP and SMTP accounts."""

import argparse
import asyncio
import os
import re
import sys
import warnings
from collections.abc import Coroutine
from dataclasses import dataclass, field
from getpass import GetPassWarning, getpass
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from eshopi_agent.integrations.smtp import (
    SmtpEndpoint,
    SmtpFailure,
    verify_imap,
    verify_smtp,
)
from eshopi_agent.persistence.database import PostgresStore, database_url
from eshopi_agent.persistence.email.account_models import (
    CredentialRow,
    EmailAccountRow,
    SmtpProfileRow,
)
from eshopi_agent.shared.outbound_email import mailbox
from eshopi_agent.worker.credential_crypto import (
    KEY_ENV,
    Binding,
    CredentialCipher,
    CredentialError,
)
from eshopi_agent.worker.credential_store import save_password, verify_key
from eshopi_agent.worker.smtp_profiles import (
    SHARED_REPLACEMENT,
    PostgresSmtpProfiles,
    SmtpSettings,
    account_selector,
)

INTEGRATION = "imap"


@dataclass(frozen=True)
class AccountConfig:
    alias: str
    host: str = field(repr=False)
    port: int
    login: str = field(repr=False)

    @classmethod
    def parse(
        cls, alias: str, host: str, port: int | None, login: str
    ) -> "AccountConfig":
        alias = alias.strip().lower()
        try:
            host = host.removesuffix(".").encode("idna").decode("ascii").lower()
        except UnicodeError:
            raise ValueError("Invalid account configuration") from None
        port = 993 if port is None else port
        if (
            not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", alias)
            or not 1 <= port <= 65535
            or not 1 <= len(host) <= 253
            or not all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in host.split(".")
            )
            or not 1 <= len(login) <= 254
            or not login.isascii()
            or any(not 32 <= ord(ch) <= 126 for ch in login)
        ):
            raise ValueError("Invalid account configuration")
        return cls(alias, host, port, login)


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
            await verify_key(session, cipher, initialize=True)
            result = await session.scalar(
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
            if result is None:
                return False
            if not await save_password(
                session,
                cipher,
                Binding(INTEGRATION, result, account.host, account.port),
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
                        & (CredentialRow.integration == INTEGRATION),
                    )
                    .where(account_selector(target))
                )
            ).one_or_none()
            if row is None:
                return None
            return PasswordTarget(
                Binding(INTEGRATION, row.id, row.host, row.port),
                row.revision,
                await _uses_shared_password(session, row.id),
            )

    async def set_password(
        self,
        target: PasswordTarget,
        login: str,
        password: str,
        cipher: CredentialCipher,
    ) -> bool:
        binding = target.binding
        if binding.integration != INTEGRATION:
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
            if await _uses_shared_password(session, binding.account_id):
                raise CredentialError(SHARED_REPLACEMENT)
            return await save_password(
                session, cipher, binding, password, expected_revision=target.revision
            )

    async def set_enabled(self, target: str, enabled: bool) -> bool:
        async with self._session.begin() as session:
            row = await session.scalar(
                select(EmailAccountRow)
                .where(account_selector(target))
                .with_for_update()
            )
            if row is None:
                return False
            if row.enabled != enabled:
                row.enabled = enabled
                row.authorization_generation += 1
            return True


async def _uses_shared_password(session: AsyncSession, account_id: UUID) -> bool:
    # Legacy credential import runs before cutover, when SMTP profiles do not exist.
    if await session.scalar(select(func.to_regclass("email_smtp_profiles"))) is None:
        return False
    mode = await session.scalar(
        select(SmtpProfileRow.credential_mode).where(
            SmtpProfileRow.account_id == account_id
        )
    )
    return mode == "shared"


def protected_input(prompt: str) -> str:
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        return getpass(prompt)


async def run_smtp_command(
    store: PostgresSmtpProfiles, args: argparse.Namespace
) -> str:
    if args.action == "disable-smtp":
        await store.disable(args.target)
        return "saved"
    snapshot = await store.snapshot(args.target)
    if snapshot is None:
        return "missing_account"
    settings = snapshot.settings
    if args.action != "configure-smtp" and settings is None:
        return "missing_smtp_profile"
    if (
        args.action == "replace-smtp-password"
        and settings
        and settings.credential_mode == "shared"
    ):
        return SHARED_REPLACEMENT
    if (
        args.action == "replace-shared-password"
        and settings
        and settings.credential_mode != "shared"
    ):
        return "account_uses_separate_credentials"
    cipher = CredentialCipher(os.environ.get(KEY_ENV, ""))
    if args.action == "configure-smtp":
        shared = args.credential_mode == "shared"
        login = (
            snapshot.imap_login if shared else protected_input("Exact SMTP username: ")
        )
        config = AccountConfig.parse("smtp", args.host, args.port, login)
        settings = SmtpSettings(
            SmtpEndpoint(config.host, config.port, args.tls, config.login),
            mailbox(args.from_address),
            args.credential_mode,
            True,
        )
        password = (
            await store.password(snapshot, snapshot.imap_binding, cipher)
            if shared
            else protected_input("SMTP password: ")
        )
    else:
        assert settings is not None
        shared = args.action == "replace-shared-password"
        if args.action == "verify-smtp":
            binding = snapshot.smtp_binding
            assert binding is not None
            password = await store.password(snapshot, binding, cipher)
        else:
            password = protected_input(
                "New shared password: " if shared else "New SMTP password: "
            )
    if shared:
        await verify_imap(
            snapshot.imap_binding.host,
            snapshot.imap_binding.port,
            snapshot.imap_login,
            password,
        )
    await verify_smtp(settings.endpoint, password)
    if args.action == "verify-smtp":
        return "verified"
    await store.save(
        snapshot,
        settings,
        password,
        cipher,
        replace_shared=args.action == "replace-shared-password",
    )
    return "saved"


async def run_command(args: argparse.Namespace) -> str:
    url = database_url(os.environ.get("ESHOPI_DATABASE_URL", ""))
    if args.action in {
        "configure-smtp",
        "verify-smtp",
        "replace-smtp-password",
        "replace-shared-password",
        "disable-smtp",
    }:
        async with PostgresSmtpProfiles(url) as smtp:
            return await run_smtp_command(smtp, args)
    async with PostgresEmailAccounts(url) as store:
        if args.action in {"disable", "enable"}:
            return (
                "saved"
                if await store.set_enabled(args.target, args.action == "enable")
                else "missing_account"
            )
        if args.action == "provision":
            cipher = CredentialCipher(os.environ.get(KEY_ENV, ""))
            config = AccountConfig.parse(
                args.target,
                args.host,
                args.port,
                protected_input("Exact IMAP username: "),
            )
            password = protected_input("IMAP password: ")
            return (
                "saved"
                if await store.provision(config, password, cipher)
                else "account_conflict"
            )
        target = await store.password_target(args.target)
        if target is None:
            return "missing_account"
        if target.shared:
            return SHARED_REPLACEMENT
        if target.revision is None:
            return "missing_credential"
        cipher = CredentialCipher(os.environ.get(KEY_ENV, ""))
        login = protected_input("Existing IMAP username: ")
        password = protected_input("New IMAP password: ")
        return (
            "saved"
            if await store.set_password(target, login, password, cipher)
            else "credential_conflict"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    provision = commands.add_parser("provision")
    provision.add_argument("target")
    provision.add_argument("--host", required=True)
    provision.add_argument("--port", type=int)
    configure = commands.add_parser("configure-smtp")
    configure.add_argument("target")
    configure.add_argument("--host", required=True)
    configure.add_argument("--port", required=True, type=int)
    configure.add_argument("--tls", required=True, choices=("implicit-tls", "starttls"))
    configure.add_argument("--from-address", required=True)
    configure.add_argument(
        "--credential-mode", required=True, choices=("shared", "separate")
    )
    for name in (
        "replace-password",
        "disable",
        "enable",
        "verify-smtp",
        "replace-smtp-password",
        "replace-shared-password",
        "disable-smtp",
    ):
        commands.add_parser(name).add_argument("target")
    result = run_operator(run_command(parser.parse_args()))
    return 0 if result in {"saved", "verified"} else 1


def run_operator(operation: Coroutine[object, object, str]) -> str:
    try:
        result = asyncio.run(
            operation,
            loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
        )
    except (CredentialError, SmtpFailure) as error:
        result = str(error)
    except (ValueError, EOFError, GetPassWarning, KeyboardInterrupt):
        result = "invalid_configuration_or_input"
    except (SQLAlchemyError, OSError):
        result = "storage_unavailable"
    print(f"credential_operation result={result}")
    return result


if __name__ == "__main__":
    raise SystemExit(main())
