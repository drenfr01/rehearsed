"""Base database service with async connection pool management and Unit of Work."""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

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

if TYPE_CHECKING:
    from app.models.scenario import Scenario


def _normalize_url_driver(raw_url: str, *, async_driver: bool) -> str:
    """Normalize a Postgres or SQLite URL string to the requested sync or async driver."""
    normalized = raw_url.replace("postgres://", "postgresql://", 1) if raw_url.startswith("postgres://") else raw_url
    if async_driver:
        if normalized.startswith(("postgresql+asyncpg://", "sqlite+aiosqlite://")):
            return normalized
        if normalized.startswith("postgresql+psycopg2://"):
            return normalized.replace("postgresql+psycopg2://", "postgresql+asyncpg://", 1)
        if normalized.startswith("postgresql://"):
            return normalized.replace("postgresql://", "postgresql+asyncpg://", 1)
        if normalized.startswith("sqlite://"):
            return normalized.replace("sqlite://", "sqlite+aiosqlite://", 1)
        return normalized

    if normalized.startswith("postgresql+asyncpg://"):
        return normalized.replace("postgresql+asyncpg://", "postgresql+psycopg2://", 1)
    if normalized.startswith("sqlite+aiosqlite://"):
        return normalized.replace("sqlite+aiosqlite://", "sqlite://", 1)
    return normalized


def _build_engine_kwargs(url_str: str, *, is_async: bool) -> dict[str, object]:
    """Build SQLAlchemy engine kwargs for SQLite or PostgreSQL using configured pool settings."""
    if url_str.startswith("sqlite"):
        kwargs: dict[str, object] = {"connect_args": {"check_same_thread": False}, "echo": False}
        if is_async and url_str == "sqlite+aiosqlite:///:memory:":
            kwargs["poolclass"] = StaticPool
        return kwargs

    return {
        "pool_pre_ping": True,
        "pool_size": settings.POSTGRES_POOL_SIZE,
        "max_overflow": settings.POSTGRES_MAX_OVERFLOW,
        "pool_timeout": settings.POSTGRES_POOL_TIMEOUT,
        "pool_recycle": settings.POSTGRES_POOL_RECYCLE,
    }


def build_database_url(*, async_driver: bool) -> URL | str:
    """Build a SQLAlchemy database URL safely for sync or async drivers."""
    override = os.getenv("TEST_DATABASE_URL") or os.getenv("DATABASE_URL")
    if override:
        return _normalize_url_driver(override, async_driver=async_driver)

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
        """Initialize empty engine slots and transitional scenario state."""
        self._engine: Engine | None = None
        self._async_engine: AsyncEngine | None = None
        self._async_session_factory: async_sessionmaker[AsyncSession] | None = None
        self._test_connection: AsyncConnection | None = None
        # Transitional until PR 4b replaces global current_scenario with per-run state.
        self.current_scenario: Scenario | None = None
        logger.info("database_service_initialized")

    def get_connection_url(self) -> str:
        """Return the sync database connection URL string."""
        url = build_database_url(async_driver=False)
        return url.render_as_string(hide_password=False) if isinstance(url, URL) else url

    def _initialize_engine(self) -> Engine:
        """Initialize and return the lazy sync engine (used by Alembic and CLI seeders)."""
        if self._engine is not None:
            return self._engine
        try:
            url = build_database_url(async_driver=False)
            engine = create_engine(url, **_build_engine_kwargs(str(url), is_async=False))
            self._engine = engine
            logger.info(
                "database_engine_initialized",
                environment=settings.ENVIRONMENT.value,
                pool_size=settings.POSTGRES_POOL_SIZE,
                max_overflow=settings.POSTGRES_MAX_OVERFLOW,
            )
            return engine
        except SQLAlchemyError as e:
            logger.error("database_initialization_error", error=str(e), environment=settings.ENVIRONMENT.value)
            raise SQLAlchemyError(f"Database initialization error: {e}") from e

    def _initialize_async_engine(self) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
        """Initialize and return the lazy async SQLAlchemy engine and session factory."""
        if self._async_engine is not None and self._async_session_factory is not None:
            return self._async_engine, self._async_session_factory
        try:
            url = build_database_url(async_driver=True)
            engine = create_async_engine(url, **_build_engine_kwargs(str(url), is_async=True))
            factory = async_sessionmaker(
                engine,
                class_=AsyncSession,
                expire_on_commit=False,
            )
            self._async_engine = engine
            self._async_session_factory = factory
            logger.info(
                "async_database_engine_initialized",
                environment=settings.ENVIRONMENT.value,
                pool_size=settings.POSTGRES_POOL_SIZE,
                max_overflow=settings.POSTGRES_MAX_OVERFLOW,
            )
            return engine, factory
        except SQLAlchemyError as e:
            logger.error("async_database_initialization_error", error=str(e), environment=settings.ENVIRONMENT.value)
            raise SQLAlchemyError(f"Async database initialization error: {e}") from e

    @property
    def engine(self) -> Engine:
        """Return or initialize the sync Engine."""
        return self._initialize_engine()

    @engine.setter
    def engine(self, engine: Engine | None) -> None:
        """Override the sync Engine (used by tests and CLI tooling)."""
        self._engine = engine

    @property
    def async_engine(self) -> AsyncEngine:
        """Return or initialize the async Engine."""
        engine, _ = self._initialize_async_engine()
        return engine

    @property
    def async_session_factory(self) -> async_sessionmaker[AsyncSession]:
        """Return or initialize the async sessionmaker."""
        _, factory = self._initialize_async_engine()
        return factory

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
            uow = UnitOfWork(db_session, db_service=self)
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
