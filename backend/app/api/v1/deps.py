"""Dependencies for API endpoints.

This module provides dependency injection functions for common services
used across API routes.
"""

from typing import Protocol

from fastapi import HTTPException

from app.models.scenario import Scenario
from app.services.database import database_service
from app.services.database.base import DatabaseService
from app.services.gemini_text_to_speech import GeminiTextToSpeech

# Create a singleton instance
text_to_speech_service = GeminiTextToSpeech()


class _OwnedResource(Protocol):
    """Protocol for resources that may be global (owner_id=None) or user-owned."""

    owner_id: int | None


def unauthorized_exception() -> HTTPException:
    """Return a uniform 401 HTTPException for authentication failures."""
    return HTTPException(
        status_code=401,
        detail="Invalid authentication credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def can_access_owned_resource(owner_id: int | None, user_id: int | None) -> bool:
    """Return True if a global or user-owned resource is accessible to *user_id*."""
    return owner_id is None or (user_id is not None and owner_id == user_id)


def can_access_scenario(scenario: Scenario, user_id: int | None) -> bool:
    """Return True if *scenario* is accessible to *user_id*."""
    return can_access_owned_resource(scenario.owner_id, user_id)


def assert_owned_resource_access[T: _OwnedResource](
    resource: T | None,
    user_id: int | None,
    resource_name: str = "Resource",
) -> T:
    """Ensure an owned resource exists and is accessible to the caller."""
    if resource is None:
        raise HTTPException(status_code=404, detail=f"{resource_name} not found")
    if not can_access_owned_resource(resource.owner_id, user_id):
        raise HTTPException(status_code=403, detail=f"Access denied to this {resource_name.lower()}")
    return resource


def assert_scenario_access(scenario: Scenario | None, user_id: int | None) -> Scenario:
    """Ensure a scenario exists and is accessible to the caller.

    Global scenarios (``owner_id is None``) are accessible to all callers.
    User-local scenarios are accessible only to their owner.
    """
    return assert_owned_resource_access(scenario, user_id, "Scenario")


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
