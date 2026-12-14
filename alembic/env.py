"""Use a protected process URL for online migrations."""

import os

from sqlalchemy import create_engine, pool
from sqlalchemy.exc import SQLAlchemyError

from alembic import context
from eshopi_agent.task_repository import CONNECT_ARGS, Base, database_url


def run_migrations() -> None:
    if context.is_offline_mode():
        raise SystemExit(
            "Run migrations online against a configured PostgreSQL database."
        )
    configured_url = context.config.attributes.get("database_url")
    url = database_url(configured_url or os.environ.get("ESHOPI_DATABASE_URL", ""))
    engine = create_engine(
        url, poolclass=pool.NullPool, hide_parameters=True, connect_args=CONNECT_ARGS
    )
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=Base.metadata)
            with context.begin_transaction():
                context.run_migrations()
    except SQLAlchemyError:
        raise SystemExit(
            "PostgreSQL migration failed. Check connectivity and permissions."
        ) from None
    finally:
        engine.dispose()


run_migrations()
