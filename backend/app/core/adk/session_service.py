"""ADK session service factory isolating Postgres ADK tables into schema ``adk``."""

from google.adk.sessions import BaseSessionService, DatabaseSessionService, InMemorySessionService
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import settings
from app.core.logging import logger
from app.services.database.base import build_database_url


def create_adk_session_service(
    *,
    force_in_memory: bool = False,
) -> tuple[BaseSessionService, AsyncEngine | None]:
    """Create the ADK session service and optional dedicated ``AsyncEngine`` for Postgres.

    On SQLite (unit tests) or when ``force_in_memory=True``, returns an
    ``InMemorySessionService`` with no engine to dispose. On Postgres, returns a
    ``DatabaseSessionService`` backed by a dedicated pool pinned to ``search_path=adk``.
    """
    if force_in_memory:
        logger.info("adk_session_service_initialized", backend="in_memory", reason="forced")
        return InMemorySessionService(), None

    url = build_database_url(async_driver=True)
    if str(url).startswith("sqlite"):
        logger.info("adk_session_service_initialized", backend="in_memory", reason="sqlite")
        return InMemorySessionService(), None

    engine = create_async_engine(
        url,
        pool_pre_ping=True,
        pool_size=settings.ADK_POSTGRES_POOL_SIZE,
        max_overflow=settings.ADK_POSTGRES_MAX_OVERFLOW,
        pool_timeout=settings.POSTGRES_POOL_TIMEOUT,
        pool_recycle=settings.POSTGRES_POOL_RECYCLE,
        connect_args={"server_settings": {"search_path": "adk"}},
    )
    logger.info(
        "adk_session_service_initialized",
        backend="postgres",
        schema="adk",
        pool_size=settings.ADK_POSTGRES_POOL_SIZE,
        max_overflow=settings.ADK_POSTGRES_MAX_OVERFLOW,
    )
    return DatabaseSessionService(db_engine=engine), engine
