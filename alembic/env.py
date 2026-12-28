"""Use a protected process URL for online migrations."""

import os

from sqlalchemy import create_engine, pool
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from alembic import context
from eshopi_agent.persistence.base import Base
from eshopi_agent.persistence.prompts import models as models
from eshopi_agent.shared import conversational_replies as conversational_replies
from eshopi_agent.shared import email_reply as email_reply
from eshopi_agent.shared import rows as rows
from eshopi_agent.shared.database import CONNECT_ARGS, database_url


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
