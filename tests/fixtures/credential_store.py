from base64 import urlsafe_b64encode
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from hashlib import sha256

from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from eshopi_agent.shared.database import PostgresStore

# A public test-only seed keeps repeated runs against a disposable database compatible.
TEST_KEY = urlsafe_b64encode(sha256(b"eshopi database test only").digest()).decode(
    "ascii"
)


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
        url, hide_parameters=True, connect_args={"options": settings}
    )
    store._engine = engine
    store._session = async_sessionmaker(engine, expire_on_commit=False)
    async with store:
        yield store
