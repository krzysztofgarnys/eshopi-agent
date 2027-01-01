from base64 import urlsafe_b64encode
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from sqlalchemy.engine import URL, Connection
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from eshopi_agent.persistence.database import CONNECT_ARGS, PostgresStore
from tests.fixtures.email_monitoring import check_pool

# A public test-only seed keeps repeated runs against a disposable database compatible.
TEST_KEY = urlsafe_b64encode(sha256(b"eshopi database test only").digest()).decode(
    "ascii"
)


@contextmanager
def restricted_roles(connection: Connection) -> Iterator[dict[str, str]]:
    schema = connection.exec_driver_sql("SELECT current_schema()").scalar_one()
    suffix = uuid4().hex[:12]
    roles = {
        kind: f"credential_{kind}_{suffix}"
        for kind in ("bot", "worker", "credential_operator", "account_lock")
    }
    for role in roles.values():
        connection.exec_driver_sql(f"CREATE ROLE {role} NOLOGIN")
    grants = Path("docs/credential-store-grants.sql").read_text(encoding="utf-8")
    grants = grants.replace("BEGIN;", "").replace("COMMIT;", "")
    grants = grants.replace("SCHEMA public", f"SCHEMA {schema}").replace(
        "public.", f"{schema}."
    )
    for kind, role in roles.items():
        grants = grants.replace(f"eshopi_{kind}", role)
    connection.exec_driver_sql(grants)
    connection.commit()
    try:
        yield roles
    finally:
        connection.rollback()
        for role in roles.values():
            connection.exec_driver_sql(f"DROP OWNED BY {role}")
            connection.exec_driver_sql(f"DROP ROLE {role}")
        connection.commit()


@asynccontextmanager
async def scoped_store[S: PostgresStore](
    store: S, url: URL, role: str | None = None
) -> AsyncIterator[S]:
    await store._engine.dispose()
    settings = url.query["options"]
    assert isinstance(settings, str)
    if role is not None:
        settings = f"{settings} -c role={role}"
    engine = create_async_engine(
        url, hide_parameters=True, connect_args={**CONNECT_ARGS, "options": settings}
    )
    check_pool(engine.sync_engine, url, role)
    store._engine = engine
    store._session = async_sessionmaker(engine, expire_on_commit=False)
    async with store:
        yield store
