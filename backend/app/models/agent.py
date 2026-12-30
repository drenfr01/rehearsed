"""Agent-related database models."""

from enum import StrEnum
from typing import (
    TYPE_CHECKING,
    Optional,
)

from sqlalchemy import CheckConstraint, Column, String
from sqlmodel import (
    Field,
    Relationship,
)

from app.models.base import BaseModel

if TYPE_CHECKING:
    from app.models.scenario import Scenario
    from app.models.user import User


class VoiceType(StrEnum):
    """Origin type of an AgentVoice entry."""

    PREBUILT = "prebuilt"
    PROMPTED = "prompted"


class VoicePitch(StrEnum):
    """Perceived pitch hint for Voice Design metadata."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class AgentVoice(BaseModel, table=True):
    """Database model for prebuilt and custom Voice Design agent voices."""

    __tablename__ = "agent_voice"
    __table_args__ = (
        CheckConstraint("voice_type IN ('prebuilt', 'prompted')", name="ck_agent_voice_voice_type"),
        CheckConstraint("pitch IS NULL OR pitch IN ('low', 'medium', 'high')", name="ck_agent_voice_pitch"),
    )

    id: int = Field(default=None, primary_key=True)
    voice_name: str = Field(...)
    display_name: str | None = Field(default=None, sa_column=Column(String(120), nullable=True))
    voice_type: str = Field(
        default=VoiceType.PREBUILT.value,
        sa_column=Column(String(32), nullable=False, server_default=VoiceType.PREBUILT.value),
    )
    prompt: str | None = Field(default=None, sa_column=Column(String(1000), nullable=True))
    base_voice: str | None = Field(default=None, sa_column=Column(String(128), nullable=True))
    gender: str | None = Field(default=None, sa_column=Column(String(32), nullable=True))
    pitch: str | None = Field(default=None, sa_column=Column(String(16), nullable=True))
    accent: str | None = Field(default=None, sa_column=Column(String(64), nullable=True))
    live_fallback_voice_name: str | None = Field(default=None, sa_column=Column(String(128), nullable=True))


class AgentPersonality(BaseModel, table=True):
    """Database model for agent personality configurations."""

    __tablename__ = "agent_personality"

    id: int = Field(default=None, primary_key=True)
    name: str = Field(...)
    personality_description: str = Field(...)

    # Owner ID: NULL means global (admin-created), user_id means user-local
    owner_id: int | None = Field(default=None, foreign_key="user.id", index=True)
    owner: Optional["User"] = Relationship()

    agents: list["Agent"] = Relationship(back_populates="agent_personality")


class Agent(BaseModel, table=True):
    """Agent model for storing chat agent prompts and metadata.

    Attributes:
        id: The primary key
        name: Name of the session (defaults to empty string)
        created_at: When the session was created
        messages: Relationship to session messages
        user: Relationship to the session owner
    """

    id: str = Field(primary_key=True)
    name: str = Field(default="")

    scenario_id: int = Field(foreign_key="scenario.id")
    scenario: "Scenario" = Relationship(back_populates="agents")

    # Display Attributes
    voice_id: int | None = Field(default=None, foreign_key="agent_voice.id")
    voice: Optional["AgentVoice"] = Relationship()
    display_text_color: str = Field(default="")
    avatar_gcs_uri: str = Field(default="")

    # System instructions for the agent
    objective: str = Field(default="")
    instructions: str = Field(default="")
    constraints: str = Field(default="")
    context: str = Field(default="")

    agent_personality_id: int = Field(foreign_key="agent_personality.id")
    agent_personality: "AgentPersonality" = Relationship(back_populates="agents")

    # Owner ID: NULL means global (admin-created), user_id means user-local
    owner_id: int | None = Field(default=None, foreign_key="user.id", index=True)
    owner: Optional["User"] = Relationship()
