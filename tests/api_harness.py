"""The whole app over a real database, for route tests.

The modules using it are skipped unless ``AUDIT_TEST_DATABASE_URL`` names a
seeded database migrated to head. Every request runs inside one transaction
that is rolled back, so nothing is left behind; still, point this at a throwaway
or local database, never a deployed one.
"""

import asyncio
import os
from functools import lru_cache

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from app import create_app
from app.core.database.manager import db_manager

URL = os.environ.get("AUDIT_TEST_DATABASE_URL")
needs_database = pytest.mark.skipif(not URL, reason="AUDIT_TEST_DATABASE_URL not set")


class Api:
    """The app behind one rolled-back connection, and SQL on the same one."""

    def __init__(self, connection, http):
        self.connection = connection
        self.http = http

    async def sql(self, statement, **params):
        return await self.connection.execute(text(statement), params)

    async def one(self, statement, **params):
        return (await self.sql(statement, **params)).first()

    async def call(self, method, path, **kwargs):
        return await self.http.request(method, path, **kwargs)


@lru_cache(maxsize=1)
def _app():
    """Building the app takes about a second, so the modules share one."""
    return create_app()


def run_api(body):
    """Run ``body(api)`` and roll everything back."""

    async def main():
        engine = create_async_engine(URL)
        try:
            async with engine.connect() as connection:
                transaction = await connection.begin()

                async def session_dependency():
                    session = AsyncSession(
                        bind=connection,
                        autoflush=False,
                        expire_on_commit=False,
                        join_transaction_mode="create_savepoint",
                    )
                    try:
                        yield session
                    finally:
                        await session.close()

                app = _app()
                app.dependency_overrides[db_manager.session_dependency] = (
                    session_dependency
                )
                transport = httpx.ASGITransport(app=app)
                try:
                    async with httpx.AsyncClient(
                        transport=transport, base_url="http://test"
                    ) as http:
                        return await body(Api(connection, http))
                finally:
                    await transaction.rollback()
        finally:
            await engine.dispose()

    return asyncio.run(main())
