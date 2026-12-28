"""Dependencies for API endpoints.

This module provides dependency injection functions for request-scoped
database sessions, Units of Work, and shared services across API routes.
"""

from collections.abc import AsyncGenerator

from fastapi import Depends, HTTPException
from google.adk.artifacts import BaseArtifactService, GcsArtifactService, InMemoryArtifactService
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Environment, settings
from app.models.scenario import Scenario
from app.services.database import UnitOfWork, database_service
from app.services.database.base import DatabaseService
from app.services.gemini_text_to_speech import GeminiTextToSpeech

# Create singleton instances
text_to_speech_service = GeminiTextToSpeech()
_artifact_service: BaseArtifactService | None = None


def unauthorized_exception() -> HTTPException:
    """Return a uniform 401 HTTPException for authentication failures."""
    return HTTPException(
        status_code=401,
        detail="Invalid authentication credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def assert_scenario_access(scenario: Scenario | None, user_id: int | None) -> Scenario:
    """Ensure a scenario exists and is accessible to the caller.

    Global scenarios (``owner_id is None``) are accessible to all callers.
    User-local scenarios are accessible only to their owner.
    """
    if scenario is None:
        raise HTTPException(status_code=404, detail="Scenario not found")
    if scenario.owner_id is not None and (user_id is None or scenario.owner_id != user_id):
        raise HTTPException(status_code=403, detail="Access denied to this scenario")
    return scenario


async def get_db_session() -> AsyncGenerator[AsyncSession]:
    """Yield a request-scoped AsyncSession committing on success and rolling back on error."""
    async with database_service.session() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def get_uow(session: AsyncSession = Depends(get_db_session)) -> UnitOfWork:
    """Provide a request-scoped UnitOfWork bound to the active AsyncSession."""
    return UnitOfWork(session)


def get_database_service() -> DatabaseService:
    """Get the singleton database service instance (used by WebSockets and health checks)."""
    return database_service


def get_text_to_speech_service() -> GeminiTextToSpeech:
    """Get the singleton text-to-speech service instance."""
    return text_to_speech_service


def get_artifact_service() -> BaseArtifactService:
    """Return ADK's GcsArtifactService in non-test configured envs, else InMemoryArtifactService."""
    global _artifact_service
    if _artifact_service is None:
        if settings.GCS_ARTIFACTS_BUCKET and settings.ENVIRONMENT != Environment.TEST:
            _artifact_service = GcsArtifactService(bucket_name=settings.GCS_ARTIFACTS_BUCKET)
        else:
            _artifact_service = InMemoryArtifactService()
    return _artifact_service
