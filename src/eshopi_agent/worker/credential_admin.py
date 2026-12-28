"""Import one legacy or pending IMAP password from a masked terminal prompt."""

import argparse
import os

from eshopi_agent.persistence.database import database_url
from eshopi_agent.persistence.email.accounts import PostgresEmailAccounts
from eshopi_agent.worker.credential_crypto import KEY_ENV, CredentialCipher
from eshopi_agent.worker.email_accounts import protected_input, run_operator


async def import_account(alias: str) -> str:
    url = database_url(os.environ.get("ESHOPI_DATABASE_URL", ""))
    cipher = CredentialCipher(os.environ.get(KEY_ENV, ""))
    async with PostgresEmailAccounts(url) as store:
        target = await store.password_target(alias)
        if target is None:
            return "missing_account"
        if target.revision is not None:
            return "already_imported"
        login = protected_input("Existing IMAP username: ")
        password = protected_input("IMAP password: ")
        if await store.set_password(target, login, password, cipher):
            return "saved"
        current = await store.password_target(alias)
        return (
            "already_imported"
            if current and current.revision is not None
            else "credential_conflict"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("alias")
    result = run_operator(import_account(parser.parse_args().alias))
    return 0 if result in {"saved", "already_imported"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
