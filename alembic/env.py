"""Run online migrations against the canonical PostgreSQL metadata.

Import every mapping group before Alembic consumes Base.metadata.
"""

import os

from sqlalchemy import create_engine, pool
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

import eshopi_agent.persistence.conversation.capability_gaps  # noqa: F401
import eshopi_agent.persistence.conversation.models  # noqa: F401
import eshopi_agent.persistence.email.account_models  # noqa: F401
import eshopi_agent.persistence.email.allowance_models  # noqa: F401
import eshopi_agent.persistence.email.mailbox_models  # noqa: F401
import eshopi_agent.persistence.email.monitoring_models  # noqa: F401
import eshopi_agent.persistence.email.outbound_models  # noqa: F401
import eshopi_agent.persistence.email.processing_models  # noqa: F401
import eshopi_agent.persistence.email.reply_models  # noqa: F401
import eshopi_agent.persistence.prompts.models  # noqa: F401
import eshopi_agent.persistence.tasks.attempt_models  # noqa: F401
import eshopi_agent.persistence.tasks.models  # noqa: F401
import eshopi_agent.persistence.workflows.models  # noqa: F401
from alembic import context
from eshopi_agent.persistence.base import Base
from eshopi_agent.persistence.database import CONNECT_ARGS, database_url


def migrate(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations() -> None:
    if context.is_offline_mode():
        raise SystemExit(
            "Run migrations online against a configured PostgreSQL database."
        )
    connection = context.config.attributes.get("connection")
    if isinstance(connection, Connection):
        migrate(connection)
        return
    configured_url = context.config.attributes.get("database_url")
    url = database_url(configured_url or os.environ.get("ESHOPI_DATABASE_URL", ""))
    engine = create_engine(
        url, poolclass=pool.NullPool, hide_parameters=True, connect_args=CONNECT_ARGS
    )
    try:
        with engine.connect() as connection:
            migrate(connection)
    except SQLAlchemyError:
        raise SystemExit(
            "PostgreSQL migration failed. Check connectivity and permissions."
        ) from None
    finally:
        engine.dispose()


run_migrations()
