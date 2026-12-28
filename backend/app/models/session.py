"""This file contains the session model for the application."""

from typing import TYPE_CHECKING

from sqlalchemy import Column, ForeignKey, Integer
from sqlmodel import Field, Relationship

from app.models.base import BaseModel

if TYPE_CHECKING:
    from app.models.user import User


class Session(BaseModel, table=True):
    """Auth session model storing active login sessions.

    ``scenario_id`` is transitional until PR 6f retires legacy ``/chatbot/*``
    and ``/scenario/set-current-by-id`` routes in favor of ``simulation_session``.
    """

    id: str = Field(primary_key=True)
    user_id: int = Field(foreign_key="user.id")
    name: str = Field(default="")
    scenario_id: int | None = Field(
        default=None,
        sa_column=Column(Integer, ForeignKey("scenario.id", ondelete="SET NULL"), nullable=True),
    )
    user: "User" = Relationship(back_populates="sessions")
