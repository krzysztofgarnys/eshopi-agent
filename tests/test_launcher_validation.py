import runpy
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager
from pathlib import Path
from typing import cast
from unittest.mock import Mock

import pytest
from psycopg.errors import InsufficientPrivilege
from sqlalchemy import Connection
from sqlalchemy.exc import OperationalError, ProgrammingError

from eshopi_agent.worker.credential_crypto import CredentialCipher

LAUNCHER = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "scripts" / "validate-launch.py")
)
database_step = cast(
    Callable[[str, str], AbstractContextManager[None]], LAUNCHER["database_step"]
)
validate_database = cast(
    Callable[[Connection, str, CredentialCipher | None], None],
    LAUNCHER["validate_database"],
)


@pytest.mark.parametrize(
    ("driver_message", "expected"),
    [
        ('FATAL: password authentication failed for user "fixture-user"', "rejected"),
        ('FATAL: database "fixture-db" does not exist', "does not exist"),
        ("Connection refused", "refused"),
        ("Unrecognized driver failure", "Check the saved connection."),
    ],
)
def test_connection_failure_reports_safe_diagnosis(
    driver_message: str, expected: str
) -> None:
    with pytest.raises(SystemExit) as failure:
        with database_step("connection", "Check the saved connection."):
            raise OperationalError(
                "fixture-query",
                {"password": "fixture-password"},
                Exception(f"{driver_message}\nfixture-secret"),
            )
    message = str(failure.value)
    assert "[connection]" in message
    assert expected in message
    assert "fixture-" not in message
    assert failure.value.__suppress_context__


def test_query_failure_reports_step_and_sqlstate_category() -> None:
    with pytest.raises(SystemExit) as failure:
        with database_step(
            "credential verifier", "Could not read public.credential_key_checks."
        ):
            raise ProgrammingError(
                "fixture-query",
                {"password": "fixture-password"},
                InsufficientPrivilege("fixture-private-driver-message"),
            )
    assert str(failure.value) == (
        "PostgreSQL validation failed [credential verifier]. Permission denied. "
        "Could not read public.credential_key_checks."
    )


def rows(*values: tuple[object, ...]) -> Iterator[Mock]:
    return iter(Mock(one=Mock(return_value=value)) for value in values)


def test_missing_classification_table_is_reported_before_privilege_check() -> None:
    connection = Mock()
    connection.exec_driver_sql.return_value.one.return_value = (
        "eshopi_worker",
        "eshopi_worker",
        "public",
    )
    connection.execute.return_value.scalar_one.side_effect = [True, False]
    with pytest.raises(
        SystemExit, match=r"schema objects.*Missing public\.email_classifications"
    ):
        validate_database(connection, "eshopi_worker", Mock(spec=CredentialCipher))


@pytest.mark.parametrize(
    ("permissions", "expected"),
    [
        ((True, False, True, False), "lacks INSERT on public.email_classifications"),
        ((True, True, True, True), "must not have UPDATE on public.credential_records"),
    ],
)
def test_worker_privilege_diagnostics_identify_exact_grant(
    permissions: tuple[bool, ...], expected: str
) -> None:
    connection = Mock()
    identity, monitor, worker = rows(
        ("eshopi_worker", "eshopi_worker", "public"), (True, True), permissions
    )
    connection.exec_driver_sql.side_effect = [
        identity,
        Mock(scalar_one=lambda: True),
        monitor,
        worker,
    ]
    connection.execute.return_value.scalar_one.return_value = True
    with pytest.raises(SystemExit, match=expected):
        validate_database(connection, "eshopi_worker", Mock(spec=CredentialCipher))


required_settings = cast(
    Callable[[str, Mapping[str, str]], list[str]], LAUNCHER["required_settings"]
)


def test_required_operator_settings_exclude_telegram_and_openai() -> None:
    assert required_settings("credential-operator", {}) == [
        "ESHOPI_DATABASE_URL",
        "ESHOPI_CREDENTIAL_KEY",
    ]


def test_worker_openai_is_optional_and_accepts_one_configuration_pair() -> None:
    env = {
        "TELEGRAM_BOT_TOKEN": "fixture",
        "TELEGRAM_AUTHORIZED_USER_ID": "42",
        "ESHOPI_DATABASE_URL": "fixture",
        "ESHOPI_CREDENTIAL_KEY": "fixture",
    }
    assert required_settings("worker", env) == []
    enabled = {**env, "ESHOPI_EMAIL_CLASSIFICATION_ENABLED": "true"}
    assert required_settings("worker", enabled) == ["OPENAI_API_KEY", "OPENAI_MODEL"]
    legacy = {**enabled, "ESHOPI_EMAIL_CLASSIFICATION_API_KEY": "fixture"}
    assert required_settings("worker", legacy) == ["ESHOPI_EMAIL_CLASSIFICATION_MODEL"]
    assert required_settings("worker", {**legacy, "OPENAI_MODEL": "fixture"}) == [
        "OPENAI_API_KEY"
    ]


def test_e2e_operator_rejects_mismatched_target_before_connecting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "ESHOPI_DATABASE_URL",
        "postgresql+psycopg://eshopi_credential_operator@127.0.0.1:5433/local",
    )
    monkeypatch.setenv("ESHOPI_CREDENTIAL_KEY", "fixture")
    validate = cast(Callable[[str, str], None], LAUNCHER["validate"])
    with pytest.raises(SystemExit, match="The E2E profile must use"):
        validate("credential-operator", "e2e")


@pytest.mark.postgres
def test_private_cluster_direct_launcher_roles() -> None:
    """Fixed names require a separate, explicitly disposable server."""
    import os
    import re
    import secrets
    from uuid import uuid4

    from alembic.config import Config
    from sqlalchemy import create_engine

    from alembic import command
    from eshopi_agent.persistence.database import database_url

    if os.getenv("FEATURE018_PRIVATE_CLUSTER") != "1":
        pytest.skip("Requires the dedicated local Feature 018 cluster")
    url = database_url(os.environ["ESHOPI_TEST_DATABASE_URL"])
    assert url.host == "127.0.0.1" and url.username == "f018_owner"
    assert re.fullmatch("f018_[a-f0-9]+_test", url.database or "")
    name = f"launcher_{uuid4().hex}_test"
    admin = create_engine(url, isolation_level="AUTOCOMMIT", hide_parameters=True)
    roles = (
        "eshopi_bot",
        "eshopi_worker",
        "eshopi_credential_operator",
        "eshopi_account_lock",
    )
    with admin.connect() as control:
        assert tuple(
            control.exec_driver_sql(
                "SELECT current_database(),current_schema(),current_user"
            ).one()
        ) == (url.database, "public", url.username)
        assert not control.exec_driver_sql(
            "SELECT 1 FROM pg_roles WHERE rolname=ANY(%s)", (list(roles),)
        ).first()
        control.exec_driver_sql(f"CREATE DATABASE {name}")
        owner = create_engine(url.set(database=name), hide_parameters=True)
        passwords: dict[str, str] = {}
        try:
            with owner.connect() as c:
                assert tuple(
                    c.exec_driver_sql(
                        "SELECT current_database(),current_schema(),current_user"
                    ).one()
                ) == (name, "public", url.username)
                c.commit()
                config = Config("alembic.ini")
                config.attributes["connection"] = c
                command.upgrade(config, "0016_workflow_engine")
                for role in roles:
                    password = secrets.token_hex(32)
                    c.exec_driver_sql(f"CREATE ROLE {role} NOLOGIN")
                    if role != "eshopi_account_lock":
                        c.exec_driver_sql(
                            f"ALTER ROLE {role} LOGIN PASSWORD '{password}'"
                        )
                    passwords[role] = password
                c.exec_driver_sql(
                    Path("docs/credential-store-grants.sql")
                    .read_text(encoding="utf-8")
                    .replace("BEGIN;", "")
                    .replace("COMMIT;", "")
                )
                c.commit()
                command.upgrade(config, "head")
                assert c.exec_driver_sql(
                    "SELECT has_table_privilege('eshopi_worker','public.email_ai_attempts','INSERT')"
                ).scalar_one()
                c.exec_driver_sql(
                    Path("docs/credential-store-grants.sql")
                    .read_text(encoding="utf-8")
                    .replace("BEGIN;", "")
                    .replace("COMMIT;", "")
                )
                c.commit()
            for role in roles[:3]:
                pool = create_engine(
                    url.set(database=name, username=role, password=passwords[role]),
                    hide_parameters=True,
                )
                try:
                    with pool.connect() as runtime:
                        assert (
                            runtime.exec_driver_sql(
                                "SELECT current_database()"
                            ).scalar_one()
                            == name
                        )
                        validate_database(runtime, role, None)
                finally:
                    pool.dispose()
            with owner.connect() as c:
                config.attributes["connection"] = c
                command.downgrade(config, "0016_workflow_engine")
                assert c.exec_driver_sql("""SELECT
                    has_table_privilege('eshopi_worker','public.email_classifications','UPDATE')
                    AND NOT has_any_column_privilege('eshopi_worker','public.email_reply_operations','INSERT')
                    AND has_table_privilege('eshopi_bot','public.result_notifications','UPDATE')""").scalar_one()
        finally:
            owner.dispose()
            control.exec_driver_sql(f"DROP DATABASE {name}")
            for role in passwords:
                control.exec_driver_sql(f"DROP ROLE IF EXISTS {role}")
    admin.dispose()
