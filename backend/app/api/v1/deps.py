"""Dependencies for API endpoints.

This module provides dependency injection functions for common services
used across API routes.
"""

from fastapi import HTTPException

from app.models.scenario import Scenario
from app.services.database import database_service
from app.services.database.base import DatabaseService
from app.services.gemini_text_to_speech import GeminiTextToSpeech

# Create a singleton instance
text_to_speech_service = GeminiTextToSpeech()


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


def get_database_service() -> DatabaseService:
    """Get the singleton database service instance.

    Returns:
        DatabaseService: The singleton database service instance.
    """
    return database_service


def get_text_to_speech_service() -> GeminiTextToSpeech:
    """Get the singleton text-to-speech service instance.

    Returns:
        GeminiTextToSpeech: The singleton text-to-speech service instance.
    """
    return text_to_speech_service
