import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import URL, Connection
from sqlalchemy.schema import CreateSchema, DropSchema

from alembic import command
from eshopi_agent.persistence.database import CONNECT_ARGS, database_url


def check_pool(engine: Engine, url: URL, role: str | None = None) -> None:
    options = url.query["options"]
    assert isinstance(options, str)
    schema = options.split("search_path=")[-1]
    assert re.fullmatch("mail_test_[a-f0-9]{32}", schema)

    @event.listens_for(engine, "checkout")
    def verify(connection: Any, *_: object) -> None:
        cursor = connection.cursor()
        try:
            cursor.execute("""SELECT current_database(), current_schema(), current_user,
              current_setting('statement_timeout'), current_setting('lock_timeout'),
              (SELECT relnamespace::regnamespace::text FROM pg_class WHERE oid=to_regclass('alembic_version')),
              (SELECT relnamespace::regnamespace::text FROM pg_class WHERE oid=to_regclass('tasks'))""")
            assert tuple(cursor.fetchone()) == (
                url.database,
                schema,
                role or url.username,
                "5s",
                "3s",
                schema,
                schema,
            )
        finally:
            cursor.close()
            connection.rollback()


SHOP = "shop.example.test"
SUPPORT = "support.example.test"


@contextmanager
def isolated_database(
    revision: str = "head",
) -> Iterator[tuple[URL, Connection, Config]]:
    raw = os.environ.get("ESHOPI_TEST_DATABASE_URL", "")
    if not raw:
        pytest.fail("Set ESHOPI_TEST_DATABASE_URL for the PostgreSQL suite.")
    url = database_url(raw)
    if not (url.database or "").endswith("_test"):
        pytest.fail("Use a disposable database ending in _test.")
    schema = f"mail_test_{uuid4().hex}"
    engine = create_engine(url, connect_args=CONNECT_ARGS)
    created = False
    try:
        with engine.begin() as connection:
            assert tuple(
                connection.exec_driver_sql(
                    "SELECT current_database(),current_schema(),current_user"
                ).one()
            ) == (url.database, "public", url.username)
            connection.execute(CreateSchema(schema))
        created = True
        scoped = url.update_query_dict(
            {"options": f"{CONNECT_ARGS['options']} -c search_path={schema}"}
        )
        with engine.connect() as connection:
            connection.exec_driver_sql(f'SET search_path TO "{schema}"')
            assert (
                connection.exec_driver_sql("SELECT current_schema()").scalar_one()
                == schema
            )
            connection.commit()
            config = Config("alembic.ini")
            config.attributes["connection"] = connection
            command.upgrade(config, revision)
            assert (
                connection.exec_driver_sql(
                    "SELECT table_schema FROM information_schema.tables WHERE table_name='alembic_version' AND table_schema=current_schema()"
                ).scalar_one()
                == schema
            )
            connection.commit()
            yield scoped, connection, config
    finally:
        if created:
            with engine.begin() as connection:
                connection.execute(DropSchema(schema, cascade=True, if_exists=True))
        engine.dispose()
