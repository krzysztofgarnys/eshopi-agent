"""Shared PostgreSQL connection configuration, sessions, and clock."""

from datetime import datetime
from typing import Self

from sqlalchemy import DateTime, func, select
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

CONNECT_ARGS = {
    "connect_timeout": 5,
    "options": "-c statement_timeout=5000 -c lock_timeout=3000",
}


def database_url(value: str) -> URL:
    try:
        url = make_url(value)
        if url.drivername != "postgresql+psycopg" or not all(
            (url.database, url.host, url.username)
        ):
            raise ValueError
        return url
    except (SQLAlchemyError, ValueError):
        raise ValueError("A valid PostgreSQL psycopg URL is required") from None


async def database_now(session: AsyncSession) -> datetime:
    return (
        await session.execute(
            select(func.clock_timestamp(type_=DateTime(timezone=True)))
        )
    ).scalar_one()


class PostgresStore:
    def __init__(self, url: URL) -> None:
        self._engine = create_async_engine(
            url, hide_parameters=True, connect_args=CONNECT_ARGS, pool_timeout=5
        )
        self._session = async_sessionmaker(self._engine, expire_on_commit=False)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._engine.dispose()
