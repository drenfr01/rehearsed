"""Base models and common column/constraint helpers for all SQLModel definitions."""

from datetime import (
    UTC,
    datetime,
)
from enum import StrEnum

from sqlalchemy import CheckConstraint, Column
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.types import JSON
from sqlmodel import (
    Field,
    SQLModel,
)


def json_column(*, nullable: bool = False) -> Column:
    """Create a JSONB column on Postgres that degrades to JSON on SQLite."""
    return Column(JSONB().with_variant(JSON(), "sqlite"), nullable=nullable)


def enum_check_constraint(column: str, enum_cls: type[StrEnum], name: str) -> CheckConstraint:
    """Build a portable SQL CHECK constraint restricting ``column`` to StrEnum values."""
    values = ", ".join(repr(member.value) for member in enum_cls)
    return CheckConstraint(f"{column} IN ({values})", name=name)


class BaseModel(SQLModel):
    """Base model with common fields."""

    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
