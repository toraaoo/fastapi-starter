from contextlib import asynccontextmanager
from functools import wraps
from typing import Optional, Any, AsyncGenerator, TypeVar, Callable, Coroutine

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlmodel.ext.asyncio.session import AsyncSession

from ...core.audit import install_session_hook
from ...core.base import AppObject
from ...core.config import settings
from ...core.exceptions import DatabaseError, AppException
from ...core.logging import get_logger
from .pool_budget import (
    connection_budget,
    max_api_connections,
    pool_fits,
    worker_count,
)

logger = get_logger(__name__)

# Hands the audit context to the audit trigger at the start of every
# transaction (core/audit/context.py).
install_session_hook()

T = TypeVar("T")


class DatabaseManager(AppObject):
    """
    Manages the database connection and sessions using SQLAlchemy's asynchronous capabilities.
    Provides methods to initialize the database engine, create sessions, and dispose of resources.
    """

    def __init__(self):
        self._engine: Optional[AsyncEngine] = None
        self._session_factory: Optional[async_sessionmaker[AsyncSession]] = None

    async def initialize(self):
        """
        Initializes the database engine and session factory.
        """
        logger.info("Initializing DatabaseManager")

        if self._engine is not None:
            raise RuntimeError("DatabaseManager is already initialized.")

        try:
            self._engine = create_async_engine(
                settings.database.url,
                pool_size=settings.database.pool_size,
                max_overflow=settings.database.max_overflow,
                pool_timeout=settings.database.pool_timeout,
            )

            self._session_factory = async_sessionmaker(
                bind=self._engine,
                class_=AsyncSession,
                autocommit=False,
                autoflush=False,
                expire_on_commit=False,
            )

            # test connection
            async with self._engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
                await self._warn_if_pool_exceeds_server(conn)

            logger.info("DatabaseManager initialized successfully")
        except Exception as e:
            raise DatabaseError(f"Failed to initialize database: {str(e)}")

    @staticmethod
    async def _warn_if_pool_exceeds_server(conn) -> None:
        """Say so at startup when the workers could ask Postgres for more
        connections than it will give. A warning only: the check must never
        be the reason the API fails to start."""
        try:
            max_connections = int(
                (await conn.execute(text("SHOW max_connections"))).scalar_one()
            )
        except Exception:  # pragma: no cover - not every backend has SHOW
            return
        workers = worker_count()
        pool_size = settings.database.pool_size
        max_overflow = settings.database.max_overflow
        if not pool_fits(workers, pool_size, max_overflow, max_connections):
            logger.warning(
                "Database pool is larger than the server allows: %s workers x "
                "(pool %s + overflow %s) = %s connections, budget %s of "
                "max_connections %s. Lower DATABASE_POOL_SIZE / "
                "DATABASE_MAX_OVERFLOW or WEB_CONCURRENCY.",
                workers,
                pool_size,
                max_overflow,
                max_api_connections(workers, pool_size, max_overflow),
                connection_budget(max_connections),
                max_connections,
            )

    @asynccontextmanager
    async def get_session(self) -> AsyncGenerator[AsyncSession, Any]:
        """
        Provides an asynchronous context manager for database sessions.
        """

        if self._session_factory is None:
            raise RuntimeError("DatabaseManager is not initialized.")

        async with self._session_factory() as session:
            try:
                yield session
            except Exception as e:
                # Skip the rollback roundtrip for clean 4xx AppExceptions, where the
                # transaction is not in a dirty state. Roll back for SQLAlchemy errors,
                # 5xx AppExceptions, and any other exception.
                is_clean_client_error = (
                    isinstance(e, AppException) and e.status_code < 500
                )
                if not is_clean_client_error:
                    await session.rollback()

                if isinstance(e, SQLAlchemyError):
                    raise DatabaseError(f"Database operation error: {str(e)}")

                raise

    async def session_dependency(self) -> AsyncGenerator[AsyncSession, None]:
        """
        Dependency injection method for FastAPI routes to get a database session.
        """

        async with self.get_session() as session:
            logger.debug("Database session created")
            try:
                yield session
            except AppException as e:
                if e.status_code >= 500:
                    logger.error(f"AppException occurred: {str(e)}", exc_info=True)
                    raise e

                raise
            except Exception as e:
                logger.error(f"Error during database session usage: {str(e)}")
                raise e
            finally:
                logger.debug("Database session closed")

    def with_session(
        self, func: Callable[..., Coroutine[Any, Any, T]]
    ) -> Callable[..., Coroutine[Any, Any, T]]:
        """
        Decorator that injects a session into an async function.
        Example:
            @db_manager.with_session
            async def do_something(db: AsyncSession):
                ...
        """

        @wraps(func)
        async def wrapper(*args, **kwargs) -> T:
            async with self.get_session() as session:
                logger.debug("Database session created for decorated function")
                return await func(*args, db=session, **kwargs)

        return wrapper

    async def dispose(self):
        """
        Disposes the database engine and session factory.
        """
        logger.info("Disposing DatabaseManager")

        if self._engine is None:
            raise RuntimeError("DatabaseManager is not initialized.")

        await self._engine.dispose()

        self._engine = None
        self._session_factory = None

    @property
    def engine(self) -> AsyncEngine:
        """
        Returns the database engine.
        """

        if self._engine is None:
            raise RuntimeError("DatabaseManager is not initialized.")

        return self._engine

    @property
    def session_factory(self) -> async_sessionmaker[AsyncSession]:
        """
        Returns the session factory.
        """

        if self._session_factory is None:
            raise RuntimeError("DatabaseManager is not initialized.")

        return self._session_factory


db_manager = DatabaseManager()
