"""Operator-only provisioning and verification for IMAP and SMTP accounts."""

import argparse
import asyncio
import os
import sys
import warnings
from collections.abc import Coroutine
from getpass import GetPassWarning, getpass

from sqlalchemy.exc import SQLAlchemyError

from eshopi_agent.integrations.smtp import SmtpFailure, verify_imap, verify_smtp
from eshopi_agent.persistence.database import database_url
from eshopi_agent.persistence.email.accounts import PostgresEmailAccounts
from eshopi_agent.persistence.email.smtp_profiles import (
    PostgresSmtpProfiles,
    SmtpSettings,
)
from eshopi_agent.shared.email_accounts import (
    SHARED_REPLACEMENT,
    AccountConfig,
    SmtpEndpoint,
)
from eshopi_agent.shared.outbound_email import mailbox
from eshopi_agent.worker.credential_crypto import (
    KEY_ENV,
    CredentialCipher,
    CredentialError,
)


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
