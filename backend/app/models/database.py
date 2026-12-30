"""Database model registry importing all SQLModel tables for metadata completeness."""

from app.models.agent import Agent, AgentPersonality, AgentVoice
from app.models.agent_llm_config import AgentLlmConfig
from app.models.avatar import Avatar
from app.models.feedback import Feedback
from app.models.llm_model import LlmModel
from app.models.scenario import Scenario
from app.models.session import Session
from app.models.simulation import (
    ActiveLiveConnection,
    InlineFeedbackRecord,
    SimulationSession,
    TurnIdempotency,
    WhiteboardHistory,
    WhiteboardState,
)
from app.models.thread import Thread
from app.models.user import User

__all__ = [
    "ActiveLiveConnection",
    "Agent",
    "AgentLlmConfig",
    "AgentPersonality",
    "AgentVoice",
    "Avatar",
    "Feedback",
    "InlineFeedbackRecord",
    "LlmModel",
    "Scenario",
    "Session",
    "SimulationSession",
    "Thread",
    "TurnIdempotency",
    "User",
    "WhiteboardHistory",
    "WhiteboardState",
]
