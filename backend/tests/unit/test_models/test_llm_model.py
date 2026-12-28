"""Unit tests for LlmModel and AgentLlmConfig models."""

from datetime import datetime
from unittest.mock import patch

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from app.models.agent_llm_config import AgentLlmConfig, AgentType
from app.models.llm_model import LlmModel
from app.seed_data.llm_seed_data import LLM_MODEL_NAMES, seed_llm_data


@pytest.mark.unit
class TestLlmModel:
    """Test LlmModel model."""

    def test_create_llm_model(self):
        model = LlmModel(name="gemini-4-carbon")
        assert model.name == "gemini-4-carbon"
        assert model.id is None

    def test_has_created_at(self):
        model = LlmModel(name="gemini-4-hydrogen")
        assert model.created_at is not None
        assert isinstance(model.created_at, datetime)


@pytest.mark.unit
class TestAgentTypeEnum:
    """Test AgentType enum."""

    def test_student_agent_value(self):
        assert AgentType.STUDENT_AGENT.value == "student_agent"

    def test_student_choice_agent_value(self):
        assert AgentType.STUDENT_CHOICE_AGENT.value == "student_choice_agent"

    def test_inline_feedback_value(self):
        assert AgentType.INLINE_FEEDBACK.value == "inline_feedback"

    def test_summary_feedback_value(self):
        assert AgentType.SUMMARY_FEEDBACK.value == "summary_feedback"

    def test_is_string(self):
        assert isinstance(AgentType.STUDENT_AGENT, str)
        assert AgentType.STUDENT_AGENT == "student_agent"

    def test_from_string(self):
        assert AgentType("student_agent") == AgentType.STUDENT_AGENT
        assert AgentType("summary_feedback") == AgentType.SUMMARY_FEEDBACK

    def test_invalid_type_raises(self):
        with pytest.raises(ValueError):
            AgentType("invalid_agent")


@pytest.mark.unit
class TestAgentLlmConfig:
    """Test AgentLlmConfig model."""

    def test_create_config(self):
        config = AgentLlmConfig(
            agent_type=AgentType.STUDENT_AGENT,
            llm_model_id=1,
        )
        assert config.agent_type == AgentType.STUDENT_AGENT
        assert config.llm_model_id == 1

    def test_has_updated_at(self):
        config = AgentLlmConfig(
            agent_type=AgentType.INLINE_FEEDBACK,
            llm_model_id=2,
        )
        assert config.updated_at is not None
        assert isinstance(config.updated_at, datetime)

    def test_all_agent_types(self):
        for agent_type in AgentType:
            config = AgentLlmConfig(agent_type=agent_type, llm_model_id=1)
            assert config.agent_type == agent_type


@pytest.mark.unit
class TestSeedLlmData:
    """Test seed_llm_data seeding and migration behavior."""

    def _make_engine(self):
        engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
        SQLModel.metadata.create_all(engine)
        return engine

    def test_seeds_gemini_4_models_on_empty_db(self):
        engine = self._make_engine()
        with patch("app.seed_data.llm_seed_data.database_service") as mock_db:
            mock_db.engine = engine
            seed_llm_data()

        with Session(engine) as session:
            models = session.exec(select(LlmModel)).all()
            assert {m.name for m in models} == set(LLM_MODEL_NAMES)
            configs = session.exec(select(AgentLlmConfig)).all()
            assert len(configs) == len(AgentType)
            models_by_id = {m.id: m.name for m in models}
            assert all(models_by_id[c.llm_model_id] == "gemini-4-hydrogen" for c in configs)

    def test_upgrades_prior_generation_models_and_preserves_active_selections(self):
        engine = self._make_engine()
        with Session(engine) as session:
            old_pro = LlmModel(name="gemini-3.1-pro-preview")
            old_flash = LlmModel(name="gemini-3-flash-preview")
            carbon = LlmModel(name="gemini-4-carbon")
            session.add_all([old_pro, old_flash, carbon])
            session.flush()
            session.add_all(
                [
                    AgentLlmConfig(agent_type=AgentType.STUDENT_AGENT, llm_model_id=old_flash.id),
                    AgentLlmConfig(agent_type=AgentType.STUDENT_CHOICE_AGENT, llm_model_id=old_flash.id),
                    AgentLlmConfig(agent_type=AgentType.INLINE_FEEDBACK, llm_model_id=old_pro.id),
                    AgentLlmConfig(agent_type=AgentType.SUMMARY_FEEDBACK, llm_model_id=carbon.id),
                ]
            )
            session.commit()

        with patch("app.seed_data.llm_seed_data.database_service") as mock_db:
            mock_db.engine = engine
            seed_llm_data()

        with Session(engine) as session:
            models = session.exec(select(LlmModel)).all()
            assert {m.name for m in models} == set(LLM_MODEL_NAMES)
            models_by_id = {m.id: m.name for m in models}
            configs = {c.agent_type: models_by_id[c.llm_model_id] for c in session.exec(select(AgentLlmConfig)).all()}
            assert configs[AgentType.STUDENT_AGENT] == "gemini-4-hydrogen"
            assert configs[AgentType.STUDENT_CHOICE_AGENT] == "gemini-4-hydrogen"
            assert configs[AgentType.INLINE_FEEDBACK] == "gemini-4-hydrogen"
            assert configs[AgentType.SUMMARY_FEEDBACK] == "gemini-4-carbon"
