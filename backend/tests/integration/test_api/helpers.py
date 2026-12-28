"""Shared factories and helpers for API integration tests."""

import uuid

from sqlmodel import Session

from app.models.agent import AgentVoice
from app.models.feedback import Feedback, FeedbackType
from app.models.scenario import Scenario
from app.models.user import User
from app.utils.auth import create_access_token


def unique_id(prefix: str) -> str:
    """Return a short unique identifier with the given prefix."""
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def unique_email(prefix: str = "test") -> str:
    """Return a unique email address for testing."""
    return f"{unique_id(prefix)}@example.com"


def create_user_with_headers(
    db_session: Session,
    prefix: str,
    *,
    is_approved: bool = True,
    is_admin: bool = False,
) -> tuple[User, dict[str, str]]:
    """Persist a user and return (user, Bearer headers using a user token)."""
    user = User(
        email=unique_email(prefix),
        hashed_password=User.hash_password("ValidPassword123!"),
        is_approved=is_approved,
        is_admin=is_admin,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    token = create_access_token(str(user.id), token_type="user")
    return user, {"Authorization": f"Bearer {token.access_token}"}


def create_scenario(
    db_session: Session,
    name: str,
    owner_id: int | None = None,
) -> Scenario:
    """Persist a global or user-local scenario."""
    scenario = Scenario(
        name=name,
        description=f"Description for {name}",
        overview=f"Overview for {name}",
        system_instructions=f"Instructions for {name}",
        initial_prompt="Hello class!",
        teaching_objectives="Practice math discourse",
        owner_id=owner_id,
    )
    db_session.add(scenario)
    db_session.commit()
    db_session.refresh(scenario)
    return scenario


def create_agent_voice(db_session: Session, voice_name: str) -> AgentVoice:
    """Persist an AgentVoice row and return it."""
    voice = AgentVoice(voice_name=voice_name)
    db_session.add(voice)
    db_session.commit()
    db_session.refresh(voice)
    return voice


def create_feedback(
    db_session: Session,
    scenario_id: int,
    *,
    owner_id: int | None = None,
    feedback_type: FeedbackType = FeedbackType.INLINE,
) -> Feedback:
    """Persist a global or user-local feedback configuration."""
    feedback = Feedback(
        feedback_type=feedback_type,
        scenario_id=scenario_id,
        objective="Coach objective",
        instructions="Coach instructions",
        constraints="Coach constraints",
        context="Coach context",
        output_format="text",
        owner_id=owner_id,
    )
    db_session.add(feedback)
    db_session.commit()
    db_session.refresh(feedback)
    return feedback
