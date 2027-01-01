"""Validate the Windows launcher configuration without echoing credentials."""

import os
import re
import sys
from collections.abc import Iterator, Mapping
from contextlib import contextmanager

from sqlalchemy import Connection, create_engine, text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from eshopi_agent.integrations.telegram_identity import telegram_identity
from eshopi_agent.persistence.database import CONNECT_ARGS, database_url
from eshopi_agent.shared.tasks import CLASSIFICATION_ENABLED
from eshopi_agent.worker.credential_crypto import CredentialCipher, CredentialError
from eshopi_agent.worker.runtime import classification_provider_variables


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

    operator = role == "eshopi_credential_operator"
    tables = ["email_accounts", "credential_records", "credential_key_checks"]
    if not operator:
        tables = ["tasks", "email_classifications", *tables]
    if role == "eshopi_bot":
        tables.append("mutation_receipts")
    tables.extend(("email_smtp_profiles", "outbound_email_payloads"))
    if not operator:
        tables.extend(("outbound_email_jobs", "outbound_email_attempts"))
    with database_step("schema objects", "Could not check the application schema."):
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
        if not operator:
            has_lock = connection.exec_driver_sql(
                "SELECT to_regprocedure('public.lock_email_account(uuid)') IS NOT NULL"
            ).scalar_one()
            if not has_lock:
                raise SystemExit(
                    "PostgreSQL validation failed [schema objects]. Missing public.lock_email_account(uuid). "
                    "Check Alembic migrations in the launcher's database."
                )

    if not operator:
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
    if role == "eshopi_bot":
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
                       has_any_column_privilege('public.email_classifications', 'SELECT'),
                       has_column_privilege('public.email_smtp_profiles', 'from_address', 'SELECT'),
                       has_column_privilege('public.email_smtp_profiles', 'login', 'SELECT'),
                       has_any_column_privilege('public.outbound_email_payloads', 'SELECT'),
                       has_any_column_privilege('public.outbound_email_attempts', 'SELECT'),
                       has_column_privilege('public.outbound_email_jobs', 'id', 'INSERT')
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
            (True, "SELECT on public.email_smtp_profiles.from_address"),
            (False, "SELECT on public.email_smtp_profiles.login"),
            (False, "SELECT on public.outbound_email_payloads"),
            (False, "SELECT on public.outbound_email_attempts"),
            (True, "INSERT on public.outbound_email_jobs.id"),
        )
    elif operator:
        with database_step(
            "credential operator privileges",
            "Could not check protected credential grants.",
        ):
            actual = connection.exec_driver_sql(
                """
                SELECT has_table_privilege('public.credential_records', 'SELECT'),
                       has_table_privilege('public.credential_records', 'INSERT'),
                       has_column_privilege('public.credential_records', 'ciphertext', 'UPDATE'),
                       has_table_privilege('public.email_smtp_profiles', 'UPDATE'),
                       has_any_column_privilege('public.outbound_email_payloads', 'SELECT')
                """
            ).one()
        expectations = (
            (True, "SELECT on public.credential_records"),
            (True, "INSERT on public.credential_records"),
            (True, "UPDATE on public.credential_records.ciphertext"),
            (True, "UPDATE on public.email_smtp_profiles"),
            (False, "SELECT on public.outbound_email_payloads"),
        )
    else:
        with database_step(
            "worker privileges", f"Could not check restricted grants for {role}."
        ):
            actual = connection.exec_driver_sql(
                """
                SELECT has_table_privilege('public.email_classifications', 'SELECT'),
                       has_table_privilege('public.email_classifications', 'INSERT'),
                       (SELECT bool_and(has_column_privilege('public.email_classifications',attname,'UPDATE')
                              = (attname IN ('status','category','reason','summary','summary_expires_at',
                                 'attempt_count','first_attempt_at','ready_at','attempt_token','finished_at',
                                 'model_id','model_duration_ms','prompt_version_id')))
                        FROM pg_attribute WHERE attrelid='public.email_classifications'::regclass
                            AND attnum>0 AND NOT attisdropped),
                       has_any_column_privilege('public.credential_records', 'UPDATE'),
                       has_table_privilege('public.email_smtp_profiles', 'SELECT'),
                       has_table_privilege('public.outbound_email_payloads', 'DELETE'),
                       has_column_privilege('public.outbound_email_jobs', 'state', 'UPDATE'),
                       has_table_privilege('public.outbound_email_attempts', 'INSERT')
                """
            ).one()
        expectations = (
            (True, "SELECT on public.email_classifications"),
            (True, "INSERT on public.email_classifications"),
            (True, "settlement-only UPDATE on public.email_classifications"),
            (False, "UPDATE on public.credential_records"),
            (True, "SELECT on public.email_smtp_profiles"),
            (True, "DELETE on public.outbound_email_payloads"),
            (True, "UPDATE on public.outbound_email_jobs.state"),
            (True, "INSERT on public.outbound_email_attempts"),
        )
    for allowed, (expected, privilege) in zip(actual, expectations, strict=True):
        if allowed != expected:
            issue = "lacks" if expected else "must not have"
            raise SystemExit(
                f"PostgreSQL validation failed [{role.removeprefix('eshopi_')} privileges]. {role} {issue} {privilege}."
            )

    if not operator:
        validate_workflow_schema(connection, role)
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
            "PostgreSQL validation failed [Fernet key]. The protected ESHOPI_CREDENTIAL_KEY does not match this database's verifier."
        ) from None


def validate_workflow_schema(connection: Connection, role: str) -> None:
    with database_step("workflow schema", "Check migration 0017 and runtime grants."):
        if (
            connection.exec_driver_sql(
                "SELECT version_num FROM public.alembic_version"
            ).scalar_one_or_none()
            != "0017_parameterized_workflows"
        ):
            raise SystemExit(
                "PostgreSQL validation failed [workflow schema]. Expected 0017_parameterized_workflows."
            )
        allowed = connection.exec_driver_sql("""
            SELECT has_function_privilege('public.lock_mailbox_grant(uuid,bigint,bigint,bigint,uuid,bigint,text)', 'EXECUTE')
                AND has_table_privilege('public.workflow_schedule_approvals','SELECT')
                AND has_column_privilege('public.workflow_runs','effective_parameters','INSERT')
                AND NOT has_column_privilege('public.workflow_runs','effective_parameters','UPDATE')
                AND NOT has_any_column_privilege('public.ai_allowance_days','UPDATE')
                AND NOT has_column_privilege('public.ai_allowance_days','first_exhausted_at','INSERT')
                AND NOT has_column_privilege('public.ai_allowance_days','exhausted_limit','INSERT')
                AND NOT has_any_column_privilege('public.ai_allowance_policies','UPDATE')
                AND NOT has_any_column_privilege('public.ai_allowance_policies','INSERT')
                AND NOT has_any_column_privilege('public.workflow_schedule_approvals','UPDATE')
                AND NOT has_any_column_privilege('public.workflow_definition_revisions','INSERT')
                AND CASE WHEN current_user='eshopi_bot' THEN
                     has_function_privilege('public.retire_paused_binding(uuid,uuid,bigint,bigint,bigint)','EXECUTE')
                     AND NOT has_table_privilege('public.workflow_schedule_bindings','DELETE')
                     AND has_column_privilege('public.email_mailbox_grants','revoked_at','UPDATE')
                     AND has_column_privilege('public.mailbox_folder_sync','reset_uidvalidity','UPDATE')
                     AND has_table_privilege('public.email_case_events','INSERT')
                     AND has_column_privilege('public.workflow_step_runs','processing_counts','SELECT')
                     AND NOT has_column_privilege('public.workflow_step_runs','output','SELECT')
                     AND NOT has_any_column_privilege('public.email_ai_attempts','UPDATE')
                ELSE has_function_privilege('public.lock_allowance_policy(bigint,bigint,bigint,text)','EXECUTE')
                     AND has_column_privilege('public.email_message_sources','id','INSERT')
                     AND NOT has_column_privilege('public.email_message_sources','case_state','INSERT,UPDATE')
                     AND NOT has_column_privilege('public.email_message_sources','case_revision','INSERT,UPDATE')
                     AND has_column_privilege('public.email_reply_operations','batch_id','INSERT')
                     AND NOT has_column_privilege('public.email_reply_operations','receipt_key','INSERT')
                     AND has_column_privilege('public.email_ai_attempts','state','UPDATE')
                     AND has_column_privilege('public.email_notice_items','state','UPDATE')
                     AND has_column_privilege('public.email_processing_items','claim_token','UPDATE')
                     AND NOT has_any_column_privilege('public.email_mailbox_grants','UPDATE')
                END
        """).scalar_one()
        if not allowed:
            raise SystemExit(
                f"PostgreSQL validation failed [workflow grants]. Check restricted privileges for {role}."
            )


def required_settings(component: str, env: Mapping[str, str]) -> list[str]:
    def enabled(name: str) -> bool:
        return env.get(name, "").strip().lower() == "true"

    required = []
    if component != "credential-operator":
        required.extend(("TELEGRAM_BOT_TOKEN", "TELEGRAM_AUTHORIZED_USER_ID"))
    if component != "bot" or enabled("ESHOPI_TASKS_ENABLED"):
        required.append("ESHOPI_DATABASE_URL")
    if component != "bot":
        required.append("ESHOPI_CREDENTIAL_KEY")
    if component == "bot" and enabled("ESHOPI_LLM_ENABLED"):
        required.extend(("OPENAI_API_KEY", "OPENAI_MODEL"))
    if component == "worker" and (
        enabled(CLASSIFICATION_ENABLED) or enabled("ESHOPI_EMAIL_REPLY_ENABLED")
    ):
        required.extend(classification_provider_variables(env))
    return [name for name in required if not env.get(name, "").strip()]


def validate(component: str, environment: str | None = None) -> None:
    env = os.environ
    reply_enabled = env.get("ESHOPI_EMAIL_REPLY_ENABLED", "").strip().lower() == "true"
    conversational = (
        env.get("ESHOPI_CONVERSATIONAL_REPLIES_ENABLED", "").strip().lower() == "true"
    )
    if conversational and (component != "bot" or not reply_enabled):
        raise SystemExit(
            "ESHOPI_CONVERSATIONAL_REPLIES_ENABLED requires Bot email reply drafting."
        )
    if (
        component == "bot"
        and reply_enabled
        and env.get("ESHOPI_TASKS_ENABLED", "").strip().lower() != "true"
    ):
        raise SystemExit("Bot reply drafting requires ESHOPI_TASKS_ENABLED.")
    missing = required_settings(component, env)
    if missing:
        raise SystemExit("Missing required settings: " + ", ".join(missing))

    provider_model = None
    if (
        component == "bot"
        and env.get("ESHOPI_LLM_ENABLED", "").strip().lower() == "true"
    ):
        provider_model = "OPENAI_MODEL"
    if component == "worker" and (
        reply_enabled or env.get(CLASSIFICATION_ENABLED, "").strip().lower() == "true"
    ):
        _, provider_model = classification_provider_variables(env)
    if provider_model is not None and not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._:-]*", env[provider_model].strip()
    ):
        raise SystemExit(f"Invalid model name in {provider_model}.")

    if component != "credential-operator":
        try:
            telegram_identity(env)
        except ValueError:
            raise SystemExit(
                "Check TELEGRAM_BOT_TOKEN and TELEGRAM_AUTHORIZED_USER_ID."
            ) from None

    if (
        component == "bot"
        and env.get("ESHOPI_TASKS_ENABLED", "").strip().lower() != "true"
    ):
        return

    role = f"eshopi_{component.replace('-', '_')}"
    try:
        url = database_url(env["ESHOPI_DATABASE_URL"])
    except ValueError:
        raise SystemExit("Check the protected ESHOPI_DATABASE_URL.") from None
    if url.username != role:
        raise SystemExit(f"The PostgreSQL URL must use the {role} login.")
    if environment == "e2e" and (url.host, url.port, url.database) != (
        "127.0.0.1",
        55438,
        "eshopi_e2e",
    ):
        raise SystemExit("The E2E profile must use 127.0.0.1:55438/eshopi_e2e.")
    if environment == "local" and url.database == "eshopi_e2e":
        raise SystemExit("Use the E2E profile for eshopi_e2e.")

    cipher = None
    if component != "bot":
        try:
            cipher = CredentialCipher(env["ESHOPI_CREDENTIAL_KEY"])
        except CredentialError:
            raise SystemExit(
                "The protected ESHOPI_CREDENTIAL_KEY is malformed."
            ) from None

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
                if conversational:
                    with database_step(
                        "conversational reply schema and grants",
                        "Apply the latest migration and credential-store-grants.sql as the database administrator.",
                    ):
                        connection.exec_driver_sql(
                            "SELECT actor_id FROM public.conversation_contexts LIMIT 0"
                        )
                        connection.exec_driver_sql(
                            "SELECT id FROM public.conversation_views LIMIT 0"
                        )
                        connection.exec_driver_sql(
                            "SELECT id FROM public.result_notifications LIMIT 0"
                        )
                if reply_enabled and component in {"bot", "worker"}:
                    with database_step(
                        "reply drafting schema and grants",
                        "Apply the latest migration and credential-store-grants.sql as the database administrator.",
                    ):
                        connection.exec_driver_sql(
                            "SELECT id FROM public.email_reply_ai_grants LIMIT 0"
                        )
                        connection.exec_driver_sql(
                            "SELECT id FROM public.email_reply_operations LIMIT 0"
                        )
                        connection.exec_driver_sql(
                            "SELECT id FROM public.email_reply_drafts LIMIT 0"
                        )
                        connection.exec_driver_sql(
                            "SELECT reply_draft_id FROM public.outbound_email_jobs LIMIT 0"
                        )
        finally:
            engine.dispose()
    except Exception:
        raise SystemExit(
            "PostgreSQL validation failed [preflight]. An unexpected validation error occurred."
        ) from None


if __name__ == "__main__":
    if (
        len(sys.argv) not in {2, 3}
        or sys.argv[1] not in {"bot", "worker", "credential-operator"}
        or (len(sys.argv) == 3 and sys.argv[2] not in {"local", "e2e"})
    ):
        raise SystemExit(
            "Choose bot, worker, or credential-operator and optionally local or e2e."
        )
    validate(sys.argv[1], sys.argv[2] if len(sys.argv) == 3 else None)
