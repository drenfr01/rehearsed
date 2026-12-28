"""Base database service with async connection pool management and Unit of Work."""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy import select
from sqlalchemy.engine import URL, Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool
from sqlmodel import create_engine

from app.core.config import Environment, settings
from app.core.logging import logger
from app.services.database.uow import UnitOfWork


def _convert_url_to_async(raw_url: str) -> str:
    """Convert a sync Postgres or SQLite URL string to its async driver equivalent."""
    if raw_url.startswith("postgresql+asyncpg://") or raw_url.startswith("sqlite+aiosqlite://"):
        return raw_url
    if raw_url.startswith("postgresql+psycopg2://"):
        return raw_url.replace("postgresql+psycopg2://", "postgresql+asyncpg://", 1)
    if raw_url.startswith("postgresql://"):
        return raw_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if raw_url.startswith("sqlite://"):
        return raw_url.replace("sqlite://", "sqlite+aiosqlite://", 1)
    return raw_url


def normalize_sync_database_url(raw_url: str) -> str:
    """Ensure Postgres URLs use the installed psycopg2 sync driver."""
    if raw_url.startswith("postgresql+asyncpg://"):
        return raw_url.replace("postgresql+asyncpg://", "postgresql+psycopg2://", 1)
    if raw_url.startswith("postgresql://"):
        return raw_url.replace("postgresql://", "postgresql+psycopg2://", 1)
    return raw_url


def build_database_url(*, async_driver: bool) -> URL | str:
    """Build a SQLAlchemy database URL safely for sync or async drivers."""
    override = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if override:
        return _convert_url_to_async(override) if async_driver else normalize_sync_database_url(override)

    drivername = "postgresql+asyncpg" if async_driver else "postgresql+psycopg2"
    if settings.ENVIRONMENT == Environment.PRODUCTION:
        return URL.create(
            drivername=drivername,
            username=settings.POSTGRES_USER,
            password=settings.POSTGRES_PASSWORD,
            database=settings.POSTGRES_DB,
            query={"host": f"/cloudsql/{settings.POSTGRES_HOST}"},
        )

    return URL.create(
        drivername=drivername,
        username=settings.POSTGRES_USER,
        password=settings.POSTGRES_PASSWORD,
        host=settings.POSTGRES_HOST,
        port=settings.POSTGRES_PORT,
        database=settings.POSTGRES_DB,
    )


class DatabaseService:
    """Manages lazy sync/async SQLAlchemy engines and request-scoped Units of Work."""

    def __init__(self) -> None:
        """Initialize empty engine slots."""
        self._engine: Engine | None = None
        self._async_engine: AsyncEngine | None = None
        self._async_session_factory: async_sessionmaker[AsyncSession] | None = None
        self._test_connection: AsyncConnection | None = None
        logger.info("database_service_initialized")

    def get_connection_url(self) -> str:
        """Return the sync database connection URL string."""
        url = build_database_url(async_driver=False)
        return url.render_as_string(hide_password=False) if hasattr(url, "render_as_string") else str(url)

    def _initialize_engine(self) -> None:
        """Initialize the lazy sync engine (used by Alembic and CLI seeders)."""
        if self._engine is not None:
            return
        try:
            url = build_database_url(async_driver=False)
            url_str = str(url)
            if url_str.startswith("sqlite"):
                self._engine = create_engine(url, connect_args={"check_same_thread": False}, echo=False)
            else:
                self._engine = create_engine(
                    url,
                    pool_pre_ping=True,
                    pool_size=settings.POSTGRES_POOL_SIZE,
                    max_overflow=settings.POSTGRES_MAX_OVERFLOW,
                    pool_timeout=30,
                    pool_recycle=1800,
                )
            logger.info(
                "database_engine_initialized",
                environment=settings.ENVIRONMENT.value,
                pool_size=settings.POSTGRES_POOL_SIZE,
                max_overflow=settings.POSTGRES_MAX_OVERFLOW,
            )
        except SQLAlchemyError as e:
            logger.error("database_initialization_error", error=str(e), environment=settings.ENVIRONMENT.value)
            raise SQLAlchemyError(f"Database initialization error: {e}")

    def _initialize_async_engine(self) -> None:
        """Initialize the lazy async SQLAlchemy engine and session factory."""
        if self._async_engine is not None and self._async_session_factory is not None:
            return
        try:
            url = build_database_url(async_driver=True)
            url_str = str(url)
            if url_str.startswith("sqlite"):
                kwargs: dict[str, object] = {"connect_args": {"check_same_thread": False}, "echo": False}
                if url_str == "sqlite+aiosqlite:///:memory:":
                    kwargs["poolclass"] = StaticPool
                self._async_engine = create_async_engine(url, **kwargs)
            else:
                self._async_engine = create_async_engine(
                    url,
                    pool_pre_ping=True,
                    pool_size=settings.POSTGRES_POOL_SIZE,
                    max_overflow=settings.POSTGRES_MAX_OVERFLOW,
                    pool_timeout=30,
                    pool_recycle=1800,
                )
            self._async_session_factory = async_sessionmaker(
                self._async_engine,
                class_=AsyncSession,
                expire_on_commit=False,
            )
            logger.info(
                "async_database_engine_initialized",
                environment=settings.ENVIRONMENT.value,
                pool_size=settings.POSTGRES_POOL_SIZE,
                max_overflow=settings.POSTGRES_MAX_OVERFLOW,
            )
        except SQLAlchemyError as e:
            logger.error("async_database_initialization_error", error=str(e), environment=settings.ENVIRONMENT.value)
            raise SQLAlchemyError(f"Async database initialization error: {e}")

    @property
    def engine(self) -> Engine:
        """Return or initialize the sync Engine."""
        self._initialize_engine()
        assert self._engine is not None  # noqa: S101
        return self._engine

    @engine.setter
    def engine(self, engine: Engine | None) -> None:
        """Override the sync Engine (used by tests and CLI tooling)."""
        self._engine = engine

    @property
    def async_engine(self) -> AsyncEngine:
        """Return or initialize the async Engine."""
        self._initialize_async_engine()
        assert self._async_engine is not None  # noqa: S101
        return self._async_engine

    @property
    def async_session_factory(self) -> async_sessionmaker[AsyncSession]:
        """Return or initialize the async sessionmaker."""
        self._initialize_async_engine()
        assert self._async_session_factory is not None  # noqa: S101
        return self._async_session_factory

    def set_async_engine(self, engine: AsyncEngine | None) -> None:
        """Override the async Engine and rebuild its sessionmaker (used by tests)."""
        self._async_engine = engine
        self._async_session_factory = (
            async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False) if engine is not None else None
        )

    def bind_test_connection(self, connection: AsyncConnection | None) -> None:
        """Bind a test transaction connection for SAVEPOINT-isolated sessions."""
        self._test_connection = connection

    def reset_engine(self) -> None:
        """Dispose and clear the sync Engine."""
        if self._engine is not None:
            self._engine.dispose()
        self._engine = None

    async def dispose_async(self) -> None:
        """Dispose and clear the async Engine and sessionmaker."""
        if self._async_engine is not None:
            await self._async_engine.dispose()
        self._async_engine = None
        self._async_session_factory = None
        self._test_connection = None

    @asynccontextmanager
    async def session(self) -> AsyncGenerator[AsyncSession]:
        """Yield an AsyncSession, using SAVEPOINT mode when bound to a test connection."""
        if self._test_connection is not None:
            async with AsyncSession(
                bind=self._test_connection,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            ) as db_session:
                yield db_session
            return

        async with self.async_session_factory() as db_session:
            yield db_session

    @asynccontextmanager
    async def unit_of_work(self) -> AsyncGenerator[UnitOfWork]:
        """Yield a transactional UnitOfWork that commits on exit or rolls back on error."""
        async with self.session() as db_session:
            uow = UnitOfWork(db_session)
            try:
                yield uow
                await db_session.commit()
            except Exception:
                await db_session.rollback()
                raise

    async def health_check(self) -> bool:
        """Check async database connectivity with a lightweight SELECT 1 query."""
        try:
            async with self.session() as db_session:
                await db_session.execute(select(1))
            return True
        except Exception as e:
            logger.error("database_health_check_failed", error=str(e))
            return False
