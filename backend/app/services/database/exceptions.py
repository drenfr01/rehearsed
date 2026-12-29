"""Domain exceptions raised by database repositories."""


class RepositoryError(Exception):
    """Base exception for data-access layer failures."""


class EntityNotFoundError(RepositoryError):
    """Raised when a requested entity does not exist."""


class DuplicateEntityError(RepositoryError):
    """Raised when creating an entity violates a unique identifier constraint."""
