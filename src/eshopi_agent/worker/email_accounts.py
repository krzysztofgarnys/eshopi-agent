"""Operator-only provisioning for immutable IMAP identities."""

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

from sqlalchemy import ColumnElement, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from eshopi_agent.shared.database import PostgresStore, database_url
from eshopi_agent.shared.rows import CredentialRow, EmailAccountRow
from eshopi_agent.worker.credential_crypto import (
    KEY_ENV,
    Binding,
    CredentialCipher,
    CredentialError,
)
from eshopi_agent.worker.credential_store import save_password, verify_key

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
                Binding(INTEGRATION, row.id, row.host, row.port), row.revision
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


def account_selector(target: str) -> ColumnElement[bool]:
    try:
        return EmailAccountRow.id == UUID(target)
    except ValueError:
        return EmailAccountRow.alias == target.strip().lower()


def protected_input(prompt: str) -> str:
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        return getpass(prompt)


async def run_command(args: argparse.Namespace) -> str:
    url = database_url(os.environ.get("ESHOPI_DATABASE_URL", ""))
    async with PostgresEmailAccounts(url) as store:
        if args.action in {"disable", "enable"}:
            return (
                "saved"
                if await store.set_enabled(args.target, args.action == "enable")
                else "missing_account"
            )
        cipher = CredentialCipher(os.environ.get(KEY_ENV, ""))
        if args.action == "provision":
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
        if target.revision is None:
            return "missing_credential"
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
    for name in ("replace-password", "disable", "enable"):
        commands.add_parser(name).add_argument("target")
    result = run_operator(run_command(parser.parse_args()))
    return 0 if result == "saved" else 1


def run_operator(operation: Coroutine[object, object, str]) -> str:
    try:
        result = asyncio.run(
            operation,
            loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
        )
    except CredentialError as error:
        result = str(error)
    except (ValueError, EOFError, GetPassWarning, KeyboardInterrupt):
        result = "invalid_configuration_or_input"
    except (SQLAlchemyError, OSError):
        result = "storage_unavailable"
    print(f"credential_operation result={result}")
    return result


if __name__ == "__main__":
    raise SystemExit(main())
