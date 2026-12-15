"""Operator-only provisioning for immutable IMAP identities."""

import argparse
import asyncio
import os
import re
import sys
from dataclasses import dataclass, field
from getpass import getpass
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from eshopi_agent.shared.database import PostgresStore, database_url
from eshopi_agent.shared.rows import EmailAccountRow

SECRET_PREFIX = "ESHOPI_IMAP_SECRET_"


@dataclass(frozen=True)
class AccountConfig:
    alias: str
    host: str = field(repr=False)
    port: int
    login: str = field(repr=False)
    credential_ref: str = field(repr=False)

    @classmethod
    def parse(
        cls, alias: str, host: str, port: int | None, login: str, credential_ref: str
    ) -> "AccountConfig":
        alias = alias.strip().lower()
        credential_ref = credential_ref.strip().upper()
        try:
            host = host.removesuffix(".").encode("idna").decode("ascii").lower()
        except UnicodeError:
            raise ValueError("Invalid account configuration") from None
        port = 993 if port is None else port
        if (
            not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", alias)
            or not re.fullmatch(r"[A-Z0-9_]{1,48}", credential_ref)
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
        return cls(alias, host, port, login, credential_ref)


class PostgresEmailAccounts(PostgresStore):
    async def provision(self, account: AccountConfig) -> bool:
        async with self._session.begin() as session:
            result = await session.scalar(
                insert(EmailAccountRow)
                .values(
                    id=uuid4(),
                    alias=account.alias,
                    host=account.host,
                    port=account.port,
                    login=account.login,
                    credential_ref=account.credential_ref,
                    enabled=True,
                    authorization_generation=1,
                )
                .on_conflict_do_nothing()
                .returning(EmailAccountRow.id)
            )
            return result is not None

    async def set_enabled(self, target: str, enabled: bool) -> bool:
        try:
            selector = EmailAccountRow.id == UUID(target)
        except ValueError:
            selector = EmailAccountRow.alias == target.strip().lower()
        async with self._session.begin() as session:
            account = await session.scalar(
                select(EmailAccountRow).where(selector).with_for_update()
            )
            if account is None:
                return False
            if account.enabled and not enabled:
                account.authorization_generation += 1
            account.enabled = enabled
            return True


async def _run(args: argparse.Namespace) -> int:
    url = database_url(os.environ.get("ESHOPI_DATABASE_URL", ""))
    async with PostgresEmailAccounts(url) as store:
        if args.operation == "provision":
            account = AccountConfig.parse(
                args.alias,
                args.host,
                args.port,
                getpass("IMAP login: "),
                args.credential_ref,
            )
            saved = await store.provision(account)
        else:
            saved = await store.set_enabled(args.alias, args.operation == "enable")
    if not saved:
        print(
            "Account change rejected. Check the alias, identity and credential reference."
        )
        return 2
    print("Account configuration saved.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Provision or change an IMAP account.")
    commands = parser.add_subparsers(dest="operation", required=True)
    provision = commands.add_parser("provision")
    provision.add_argument("alias")
    provision.add_argument("--host", required=True)
    provision.add_argument("--port", type=int)
    provision.add_argument("--credential-ref", required=True)
    for action in ("enable", "disable"):
        commands.add_parser(action).add_argument("alias")
    args = parser.parse_args()
    try:
        factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        return asyncio.run(_run(args), loop_factory=factory)
    except (ValueError, SQLAlchemyError, EOFError):
        print("Account change could not be verified.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
