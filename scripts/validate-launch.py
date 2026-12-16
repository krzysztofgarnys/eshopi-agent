"""Validate the Windows launcher configuration without echoing credentials."""

import os
import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, create_engine, text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from eshopi_agent.shared.database import CONNECT_ARGS, database_url
from eshopi_agent.shared.telegram_identity import telegram_identity
from eshopi_agent.worker.credential_crypto import CredentialCipher, CredentialError


def connection_detail(error: BaseException) -> str | None:
    # libpq can report startup failures before SQLSTATE is available. Match known
    # English diagnostics and return fixed labels, never the driver's message.
    message = str(error)
    if re.search(r'FATAL:\s+password authentication failed for user "', message):
        return "PostgreSQL rejected the saved role credentials."
    if re.search(r'FATAL:\s+database "[^"\r\n]+" does not exist', message):
        return "The database named in the saved connection URL does not exist."
    if re.search(r'FATAL:\s+role "[^"\r\n]+" does not exist', message):
        return "The configured PostgreSQL role does not exist."
    if re.search(r"FATAL:\s+no pg_hba\.conf entry for ", message):
        return "The server's connection policy rejected this login."
    if "Connection refused" in message:
        return "The PostgreSQL endpoint refused the connection."
    if "timeout expired" in message or "Connection timed out" in message:
        return "The PostgreSQL connection timed out."
    return None


@contextmanager
def database_step(step: str, hint: str) -> Iterator[None]:
    try:
        yield
    except SQLAlchemyError as error:
        state = (
            getattr(error.orig, "sqlstate", None)
            if isinstance(error, DBAPIError)
            else None
        )
        detail = (
            {
                "28P01": "Authentication was rejected.",
                "28000": "The connection is not authorized.",
                "3D000": "The database does not exist.",
                "42501": "Permission denied.",
                "42P01": "A required relation does not exist.",
                "42883": "A required function does not exist.",
                "57014": "The validation query was canceled or timed out.",
            }.get(state)
            if isinstance(state, str)
            else None
        )
        # Exception messages, SQL parameters and connection URLs may contain secrets.
        if (
            detail is None
            and step == "connection"
            and isinstance(error, DBAPIError)
            and error.orig is not None
        ):
            detail = connection_detail(error.orig)
        explanation = f"{detail} {hint}" if detail else hint
        raise SystemExit(
            f"PostgreSQL validation failed [{step}]. {explanation}"
        ) from None


def validate_database(
    connection: Connection, role: str, cipher: CredentialCipher | None
) -> None:
    with database_step("session identity", "Could not read the login role and schema."):
        effective, login, schema = connection.exec_driver_sql(
            "SELECT current_user, session_user, current_schema()"
        ).one()
    if (effective, login) != (role, role):
        raise SystemExit(
            f"PostgreSQL validation failed [session role]. Connect directly as {role}."
        )
    if schema != "public":
        raise SystemExit(
            "PostgreSQL validation failed [search path]. The current schema must be public."
        )

    tables = [
        "tasks",
        "email_classifications",
        "credential_records",
        "credential_key_checks",
    ]
    if cipher is None:
        tables.extend(("email_accounts", "mutation_receipts"))
    with database_step("schema objects", "Could not check the Feature 008 schema."):
        for table in tables:
            exists = connection.execute(
                text("SELECT to_regclass(:name) IS NOT NULL"),
                {"name": f"public.{table}"},
            ).scalar_one()
            if not exists:
                raise SystemExit(
                    f"PostgreSQL validation failed [schema objects]. Missing public.{table}. "
                    "Check Alembic migrations in the launcher's database."
                )
        has_lock = connection.exec_driver_sql(
            "SELECT to_regprocedure('public.lock_email_account(uuid)') IS NOT NULL"
        ).scalar_one()
        if not has_lock:
            raise SystemExit(
                "PostgreSQL validation failed [schema objects]. Missing public.lock_email_account(uuid). "
                "Check Alembic migrations in the launcher's database."
            )

    with database_step(
        "monitor privileges",
        f"Could not check task and account-lock grants for {role}.",
    ):
        tasks_ok, lock_ok = connection.exec_driver_sql(
            """
            SELECT has_table_privilege('public.tasks', 'SELECT'),
                   has_function_privilege('public.lock_email_account(uuid)', 'EXECUTE')
            """
        ).one()
    if not tasks_ok:
        raise SystemExit(
            f"PostgreSQL validation failed [monitor privileges]. {role} lacks SELECT on public.tasks."
        )
    if not lock_ok:
        raise SystemExit(
            f"PostgreSQL validation failed [monitor privileges]. {role} lacks EXECUTE on public.lock_email_account(uuid)."
        )

    expectations: tuple[tuple[bool, str], ...]
    if cipher is None:
        with database_step(
            "bot privileges", f"Could not check restricted grants for {role}."
        ):
            actual = connection.exec_driver_sql(
                """
                SELECT has_column_privilege('public.email_accounts', 'alias', 'SELECT'),
                       has_column_privilege('public.email_accounts', 'host', 'SELECT'),
                       has_column_privilege('public.email_accounts', 'port', 'SELECT'),
                       has_table_privilege('public.mutation_receipts', 'SELECT'),
                       has_column_privilege('public.email_accounts', 'login', 'SELECT'),
                       has_any_column_privilege('public.credential_records', 'SELECT'),
                       has_any_column_privilege('public.credential_key_checks', 'SELECT'),
                       has_any_column_privilege('public.email_classifications', 'SELECT')
                """
            ).one()
        expectations = (
            (True, "SELECT on public.email_accounts.alias"),
            (True, "SELECT on public.email_accounts.host"),
            (True, "SELECT on public.email_accounts.port"),
            (True, "SELECT on public.mutation_receipts"),
            (False, "SELECT on public.email_accounts.login"),
            (False, "SELECT on public.credential_records"),
            (False, "SELECT on public.credential_key_checks"),
            (False, "SELECT on public.email_classifications"),
        )
    else:
        with database_step(
            "worker privileges", f"Could not check restricted grants for {role}."
        ):
            actual = connection.exec_driver_sql(
                """
                SELECT has_table_privilege('public.email_classifications', 'SELECT'),
                       has_table_privilege('public.email_classifications', 'INSERT'),
                       has_table_privilege('public.email_classifications', 'UPDATE'),
                       has_any_column_privilege('public.credential_records', 'UPDATE')
                """
            ).one()
        expectations = (
            (True, "SELECT on public.email_classifications"),
            (True, "INSERT on public.email_classifications"),
            (True, "UPDATE on public.email_classifications"),
            (False, "UPDATE on public.credential_records"),
        )
    for allowed, (expected, privilege) in zip(actual, expectations, strict=True):
        if allowed != expected:
            issue = "lacks" if expected else "must not have"
            raise SystemExit(
                f"PostgreSQL validation failed [{role.removeprefix('eshopi_')} privileges]. {role} {issue} {privilege}."
            )

    if cipher is None:
        return
    with database_step(
        "credential verifier", "Could not read public.credential_key_checks."
    ):
        key_check = connection.exec_driver_sql(
            "SELECT deployment_challenge, encryption_key_check FROM public.credential_key_checks WHERE id = 1"
        ).one_or_none()
    if key_check is None:
        with database_step(
            "credential records",
            "Could not check whether public.credential_records contains credentials.",
        ):
            populated = connection.exec_driver_sql(
                "SELECT EXISTS (SELECT 1 FROM public.credential_records)"
            ).scalar_one()
        if populated:
            raise SystemExit(
                "PostgreSQL validation failed [credential verifier]. The populated credential store has no key verifier."
            )
        return
    try:
        cipher.verify_key(*key_check)
    except (CredentialError, AttributeError, TypeError):
        raise SystemExit(
            "PostgreSQL validation failed [Fernet key]. The protected worker key does not match this database's verifier."
        ) from None


def validate(component: str) -> None:
    try:
        telegram_identity(os.environ)
    except ValueError:
        raise SystemExit("Check the Telegram token and authorized user ID.") from None

    if component == "bot" and os.environ.get("ESHOPI_TASKS_ENABLED") != "true":
        return

    role = f"eshopi_{component}"
    try:
        url = database_url(os.environ.get("ESHOPI_DATABASE_URL", ""))
    except ValueError:
        raise SystemExit("Check the protected PostgreSQL connection URL.") from None
    if url.username != role:
        raise SystemExit(f"The PostgreSQL URL must use the {role} login.")

    cipher = None
    if component == "worker":
        try:
            cipher = CredentialCipher(os.environ.get("ESHOPI_CREDENTIAL_KEY", ""))
        except CredentialError:
            raise SystemExit("The protected worker Fernet key is malformed.") from None

    with database_step(
        "connection setup", "Check the protected PostgreSQL URL and installed driver."
    ):
        engine = create_engine(url, hide_parameters=True, connect_args=CONNECT_ARGS)
    try:
        try:
            with database_step(
                "connection",
                f"Check the server, database, and saved password for {role}.",
            ):
                connection = engine.connect()
            with connection:
                validate_database(connection, role, cipher)
        finally:
            engine.dispose()
    except Exception:
        raise SystemExit(
            "PostgreSQL validation failed [preflight]. An unexpected validation error occurred."
        ) from None


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in {"bot", "worker"}:
        raise SystemExit("Choose the bot or worker launcher.")
    validate(sys.argv[1])
