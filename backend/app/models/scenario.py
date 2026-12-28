"""This file contains the scenario model for the application."""

from typing import TYPE_CHECKING, Any, Optional

import sqlalchemy as sa
from sqlalchemy import Boolean, Column, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.types import JSON
from sqlmodel import Field, Relationship

from app.models.base import BaseModel

if TYPE_CHECKING:
    from app.models.agent import Agent
    from app.models.feedback import Feedback
    from app.models.user import User


class Scenario(BaseModel, table=True):
    """Database model for scenario configurations."""

    id: int = Field(default=None, primary_key=True)
    name: str = Field(default=None)
    description: str = Field(default=None)
    overview: str = Field(default=None)
    system_instructions: str = Field(default=None)
    initial_prompt: str = Field(default=None)
    teaching_objectives: str = Field(default=None)

    whiteboard_enabled: bool = Field(
        default=False,
        sa_column=Column(Boolean, nullable=False, server_default=sa.false()),
    )
    in_the_moment_feedback_enabled: bool = Field(
        default=True,
        sa_column=Column(Boolean, nullable=False, server_default=sa.true()),
    )
    initial_whiteboard_state: dict[str, Any] | None = Field(
        default=None,
        sa_column=Column(JSONB().with_variant(JSON(), "sqlite"), nullable=True),
    )
    representation_rules: str = Field(
        default="",
        sa_column=Column(Text, nullable=False, server_default=""),
    )

    # Owner ID: NULL means global (admin-created), user_id means user-local
    owner_id: int | None = Field(default=None, foreign_key="user.id", index=True)
    owner: Optional["User"] = Relationship()

    agents: list["Agent"] = Relationship(back_populates="scenario")
    feedbacks: list["Feedback"] = Relationship(back_populates="scenario")
