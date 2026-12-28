import os
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import create_engine
from sqlalchemy.engine import URL, Connection
from sqlalchemy.schema import CreateSchema, DropSchema

from alembic import command
from eshopi_agent.persistence.database import database_url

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
    engine = create_engine(url)
    try:
        with engine.begin() as connection:
            connection.execute(CreateSchema(schema))
        scoped = url.update_query_dict({"options": f"-c search_path={schema}"})
        with engine.connect() as connection:
            connection.exec_driver_sql(f'SET search_path TO "{schema}"')
            connection.commit()
            config = Config("alembic.ini")
            config.attributes["connection"] = connection
            command.upgrade(config, revision)
            yield scoped, connection, config
    finally:
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True, if_exists=True))
        engine.dispose()
