"""Integration tests for the idempotent seed CLI and import-time hygiene."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlmodel import Session, select

from app.models.agent import Agent, AgentPersonality, AgentVoice
from app.models.agent_llm_config import AgentLlmConfig
from app.models.avatar import Avatar
from app.models.feedback import Feedback
from app.models.llm_model import LlmModel
from app.models.scenario import Scenario
from app.seed_data.cli import seed_all


def _table_counts(db_session: Session) -> dict[str, int]:
    """Return row counts across all seeded tables."""
    models = {
        "scenario": Scenario,
        "agent_personality": AgentPersonality,
        "agent_voice": AgentVoice,
        "avatar": Avatar,
        "agent": Agent,
        "feedback": Feedback,
        "llm_model": LlmModel,
        "agent_llm_config": AgentLlmConfig,
    }
    return {name: len(db_session.exec(select(model)).all()) for name, model in models.items()}


@pytest.mark.integration
def test_seed_all_is_idempotent(sync_db_session: Session):
    """Running seed_all twice populates all reference tables with identical counts."""
    seed_all()
    first_counts = _table_counts(sync_db_session)

    for table_name, count in first_counts.items():
        assert count > 0, f"Expected seeded rows in {table_name}, got 0"

    seed_all()
    second_counts = _table_counts(sync_db_session)
    assert second_counts == first_counts


@pytest.mark.unit
def test_importing_main_does_not_seed_database():
    """Importing app.main in a fresh non-test process must not initialize the DB engine."""
    backend_dir = Path(__file__).resolve().parents[3]
    env = os.environ.copy()
    env.pop("TEST_DATABASE_URL", None)
    env["APP_ENV"] = "development"
    env["JWT_SECRET_KEY"] = "x" * 40  # Dummy value to satisfy Settings validation in development mode.

    result = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-c",
            "import app.main; from app.services.database import database_service; "
            "assert database_service._engine is None, 'DB engine was initialized at import time'",
        ],
        cwd=str(backend_dir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"Fresh import failed:\nSTDOUT: {result.stdout}\nSTDERR: {result.stderr}"
