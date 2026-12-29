"""Agent-to-LLM configuration database models and capability validation."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Optional

from sqlalchemy import Column, String
from sqlmodel import Field, Relationship

from app.models.base import BaseModel, enum_check_constraint

if TYPE_CHECKING:
    from app.models.llm_model import LlmModel


class AgentType(StrEnum):
    """Enumeration of agent types configured via the database."""

    STUDENT_AGENT = "student_agent"
    STUDENT_CHOICE_AGENT = "student_choice_agent"
    VOICE_INGRESS = "voice_ingress"
    INLINE_FEEDBACK = "inline_feedback"
    SUMMARY_FEEDBACK = "summary_feedback"


class ThinkingLevel(StrEnum):
    """Supported Gemini thinking effort levels stored per agent role."""

    MINIMAL = "minimal"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"


MODEL_ALLOWED_THINKING_LEVELS: dict[str, tuple[ThinkingLevel, ...]] = {
    "gemini-helium": (
        ThinkingLevel.MINIMAL,
        ThinkingLevel.LOW,
        ThinkingLevel.MEDIUM,
        ThinkingLevel.HIGH,
    ),
    "gemini-4-neon": (
        ThinkingLevel.LOW,
        ThinkingLevel.MEDIUM,
        ThinkingLevel.HIGH,
        ThinkingLevel.XHIGH,
    ),
    "gemini-decision-2": (ThinkingLevel.MINIMAL,),
}

MODEL_ALLOWED_AGENT_TYPES: dict[str, tuple[AgentType, ...]] = {
    "gemini-decision-2": (AgentType.STUDENT_CHOICE_AGENT,),
}

DEFAULT_ALLOWED_THINKING_LEVELS: tuple[ThinkingLevel, ...] = (
    ThinkingLevel.LOW,
    ThinkingLevel.MEDIUM,
    ThinkingLevel.HIGH,
)


def get_allowed_thinking_levels(model_name: str) -> tuple[ThinkingLevel, ...]:
    """Return the allowed ThinkingLevel values for ``model_name``."""
    return MODEL_ALLOWED_THINKING_LEVELS.get(model_name, DEFAULT_ALLOWED_THINKING_LEVELS)


def validate_model_for_agent_type(model_name: str, agent_type: AgentType) -> None:
    """Reject models that are restricted to specific agent roles (e.g. Decisions-only models)."""
    allowed_roles = MODEL_ALLOWED_AGENT_TYPES.get(model_name)
    if allowed_roles is None and model_name.strip().lower().startswith("gemini-decision"):
        allowed_roles = (AgentType.STUDENT_CHOICE_AGENT,)
    if allowed_roles is not None and agent_type not in allowed_roles:
        allowed_names = [role.value for role in allowed_roles]
        raise ValueError(
            f"Model '{model_name}' is only supported for agent types {allowed_names}, not '{agent_type.value}'."
        )


class AgentLlmConfig(BaseModel, table=True):
    """Maps each agent type to its configured LLM model and thinking level."""

    __tablename__ = "agent_llm_config"
    __table_args__ = (
        enum_check_constraint("agent_type", AgentType, "ck_agent_llm_config_agent_type"),
        enum_check_constraint("thinking_level", ThinkingLevel, "ck_agent_llm_config_thinking_level"),
    )

    id: int = Field(default=None, primary_key=True)
    agent_type: AgentType = Field(
        sa_column=Column(String(64), unique=True, index=True, nullable=False),
        description="The agent type",
    )
    llm_model_id: int = Field(foreign_key="llm_model.id", description="The LLM model assigned to this agent")
    thinking_level: ThinkingLevel = Field(
        default=ThinkingLevel.LOW,
        sa_column=Column(String(16), nullable=False, server_default=ThinkingLevel.LOW.value),
        description="Configured Gemini thinking level for this agent role",
    )
    llm_model: Optional["LlmModel"] = Relationship()

    updated_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        description="Timestamp of last update",
    )
