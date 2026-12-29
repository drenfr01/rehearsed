"""Database services package."""

from app.services.database.base import DatabaseService, build_database_url
from app.services.database.database import database_service
from app.services.database.exceptions import (
    DuplicateEntityError,
    EntityNotFoundError,
    RepositoryError,
)
from app.services.database.uow import UnitOfWork

__all__ = [
    "DatabaseService",
    "DuplicateEntityError",
    "EntityNotFoundError",
    "RepositoryError",
    "UnitOfWork",
    "build_database_url",
    "database_service",
]
