"""Unit tests for LlmModel and AgentLlmConfig models."""

from datetime import datetime
from unittest.mock import patch

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from app.models.agent_llm_config import (
    AgentLlmConfig,
    AgentType,
    ThinkingLevel,
    get_allowed_agent_types,
    get_allowed_thinking_levels,
)
from app.models.llm_model import LlmModel
from app.seed_data.llm_seed_data import DEFAULT_AGENT_LLM_MAP, LLM_MODEL_NAMES, seed_llm_data


@pytest.mark.unit
class TestLlmModel:
    """Test LlmModel model."""

    def test_create_llm_model(self):
        model = LlmModel(name="gemini-4-neon")
        assert model.name == "gemini-4-neon"
        assert model.id is None

    def test_has_created_at(self):
        model = LlmModel(name="gemini-helium")
        assert model.created_at is not None
        assert isinstance(model.created_at, datetime)


@pytest.mark.unit
class TestAgentTypeEnum:
    """Test AgentType and ThinkingLevel enums."""

    def test_student_agent_value(self):
        assert AgentType.STUDENT_AGENT.value == "student_agent"

    def test_student_choice_agent_value(self):
        assert AgentType.STUDENT_CHOICE_AGENT.value == "student_choice_agent"

    def test_voice_ingress_value(self):
        assert AgentType.VOICE_INGRESS.value == "voice_ingress"

    def test_inline_feedback_value(self):
        assert AgentType.INLINE_FEEDBACK.value == "inline_feedback"

    def test_summary_feedback_value(self):
        assert AgentType.SUMMARY_FEEDBACK.value == "summary_feedback"

    def test_gemini_live_value(self):
        assert AgentType.GEMINI_LIVE.value == "gemini_live"

    def test_is_string(self):
        assert isinstance(AgentType.STUDENT_AGENT, str)
        assert AgentType.STUDENT_AGENT == "student_agent"

    def test_from_string(self):
        assert AgentType("student_agent") == AgentType.STUDENT_AGENT
        assert AgentType("voice_ingress") == AgentType.VOICE_INGRESS
        assert AgentType("summary_feedback") == AgentType.SUMMARY_FEEDBACK

    def test_invalid_type_raises(self):
        with pytest.raises(ValueError):
            AgentType("invalid_agent")

    def test_allowed_thinking_levels_by_model(self):
        assert get_allowed_thinking_levels("gemini-helium") == (
            ThinkingLevel.MINIMAL,
            ThinkingLevel.LOW,
            ThinkingLevel.MEDIUM,
            ThinkingLevel.HIGH,
        )
        assert get_allowed_thinking_levels("gemini-4-neon") == (
            ThinkingLevel.LOW,
            ThinkingLevel.MEDIUM,
            ThinkingLevel.HIGH,
            ThinkingLevel.XHIGH,
        )
        assert get_allowed_thinking_levels("gemini-decision-2") == (ThinkingLevel.MINIMAL,)
        assert get_allowed_thinking_levels("gemini-live-1") == (
            ThinkingLevel.MINIMAL,
            ThinkingLevel.LOW,
            ThinkingLevel.MEDIUM,
            ThinkingLevel.HIGH,
        )
        assert get_allowed_thinking_levels("unknown-future-model") == (
            ThinkingLevel.LOW,
            ThinkingLevel.MEDIUM,
            ThinkingLevel.HIGH,
        )

    def test_allowed_agent_types_by_model(self):
        assert get_allowed_agent_types("gemini-live-1") == (AgentType.GEMINI_LIVE,)
        assert get_allowed_agent_types("gemini-decision-2") == (AgentType.STUDENT_CHOICE_AGENT,)
        assert AgentType.GEMINI_LIVE not in get_allowed_agent_types("gemini-helium")
        assert AgentType.STUDENT_AGENT in get_allowed_agent_types("gemini-helium")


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

    def test_seeds_helium_and_neon_with_latency_first_defaults(self):
        engine = self._make_engine()
        with patch("app.seed_data.llm_seed_data.database_service") as mock_db:
            mock_db.engine = engine
            seed_llm_data()

        with Session(engine) as session:
            models = session.exec(select(LlmModel)).all()
            expected_models = {
                "gemini-helium",
                "gemini-4-neon",
                "gemini-decision-2",
                "gemini-live-1",
                "gemini-3.8-flash-lite-tts",
                "gemini-3.8-flash-tts",
            }
            assert {m.name for m in models} == expected_models
            assert set(LLM_MODEL_NAMES) == expected_models
            models_by_id = {m.id: m.name for m in models}
            configs = {c.agent_type: c for c in session.exec(select(AgentLlmConfig)).all()}
            assert len(configs) == len(AgentType)
            assert models_by_id[configs[AgentType.STUDENT_CHOICE_AGENT].llm_model_id] == "gemini-decision-2"
            for agent_type, (expected_model, expected_thinking) in DEFAULT_AGENT_LLM_MAP.items():
                assert models_by_id[configs[agent_type].llm_model_id] == expected_model
                assert configs[agent_type].thinking_level == expected_thinking

    def test_remaps_obsolete_models_and_clamps_disallowed_thinking_level(self):
        engine = self._make_engine()
        with Session(engine) as session:
            old_hydrogen = LlmModel(name="gemini-4-hydrogen")
            old_carbon = LlmModel(name="gemini-4-carbon")
            neon = LlmModel(name="gemini-4-neon")
            session.add_all([old_hydrogen, old_carbon, neon])
            session.flush()
            session.add_all(
                [
                    AgentLlmConfig(
                        agent_type=AgentType.STUDENT_AGENT,
                        llm_model_id=old_hydrogen.id,
                        thinking_level=ThinkingLevel.HIGH,
                    ),
                    AgentLlmConfig(
                        agent_type=AgentType.STUDENT_CHOICE_AGENT,
                        llm_model_id=old_hydrogen.id,
                        thinking_level=ThinkingLevel.LOW,
                    ),
                    AgentLlmConfig(
                        agent_type=AgentType.INLINE_FEEDBACK,
                        llm_model_id=old_carbon.id,
                        thinking_level=ThinkingLevel.MEDIUM,
                    ),
                    AgentLlmConfig(
                        agent_type=AgentType.SUMMARY_FEEDBACK,
                        llm_model_id=neon.id,
                        thinking_level=ThinkingLevel.MINIMAL,  # invalid for gemini-4-neon -> clamped to LOW
                    ),
                ]
            )
            session.commit()

        with patch("app.seed_data.llm_seed_data.database_service") as mock_db:
            mock_db.engine = engine
            seed_llm_data()

        with Session(engine) as session:
            models = session.exec(select(LlmModel)).all()
            assert {m.name for m in models} == {
                "gemini-helium",
                "gemini-4-neon",
                "gemini-decision-2",
                "gemini-live-1",
                "gemini-3.8-flash-lite-tts",
                "gemini-3.8-flash-tts",
            }
            models_by_id = {m.id: m.name for m in models}
            configs = {c.agent_type: c for c in session.exec(select(AgentLlmConfig)).all()}

            assert models_by_id[configs[AgentType.STUDENT_AGENT].llm_model_id] == "gemini-helium"
            assert configs[AgentType.STUDENT_AGENT].thinking_level == ThinkingLevel.LOW
            assert models_by_id[configs[AgentType.STUDENT_CHOICE_AGENT].llm_model_id] == "gemini-decision-2"
            assert configs[AgentType.STUDENT_CHOICE_AGENT].thinking_level == ThinkingLevel.MINIMAL
            assert models_by_id[configs[AgentType.VOICE_INGRESS].llm_model_id] == "gemini-helium"
            assert configs[AgentType.VOICE_INGRESS].thinking_level == ThinkingLevel.MINIMAL
            assert models_by_id[configs[AgentType.INLINE_FEEDBACK].llm_model_id] == "gemini-helium"
            assert configs[AgentType.INLINE_FEEDBACK].thinking_level == ThinkingLevel.LOW
            assert models_by_id[configs[AgentType.SUMMARY_FEEDBACK].llm_model_id] == "gemini-4-neon"
            assert configs[AgentType.SUMMARY_FEEDBACK].thinking_level == ThinkingLevel.LOW
            assert models_by_id[configs[AgentType.GEMINI_LIVE].llm_model_id] == "gemini-live-1"
            assert configs[AgentType.GEMINI_LIVE].thinking_level == ThinkingLevel.MINIMAL


@pytest.mark.unit
class TestResolveThinkingLevel:
    """Direct unit tests for AgentLlmConfigRepository's thinking level resolver."""

    def test_explicit_valid_and_invalid_levels(self):
        from app.services.database.agent_llm_config import _resolve_thinking_level

        assert _resolve_thinking_level("gemini-helium", ThinkingLevel.MINIMAL, None) == ThinkingLevel.MINIMAL
        assert _resolve_thinking_level("gemini-4-neon", ThinkingLevel.XHIGH, None) == ThinkingLevel.XHIGH
        with pytest.raises(ValueError, match="not supported"):
            _resolve_thinking_level("gemini-4-neon", ThinkingLevel.MINIMAL, None)

    def test_omitted_level_preserves_valid_or_clamps_invalid(self):
        from app.services.database.agent_llm_config import _resolve_thinking_level

        valid_existing = AgentLlmConfig(
            agent_type=AgentType.SUMMARY_FEEDBACK,
            llm_model_id=1,
            thinking_level=ThinkingLevel.HIGH,
        )
        assert _resolve_thinking_level("gemini-4-neon", None, valid_existing) == ThinkingLevel.HIGH

        invalid_existing = AgentLlmConfig(
            agent_type=AgentType.VOICE_INGRESS,
            llm_model_id=1,
            thinking_level=ThinkingLevel.MINIMAL,
        )
        assert _resolve_thinking_level("gemini-4-neon", None, invalid_existing) == ThinkingLevel.LOW
        assert _resolve_thinking_level("gemini-helium", None, None) == ThinkingLevel.MINIMAL

    def test_decision_model_is_restricted_to_student_choice_agent(self):
        from app.models.agent_llm_config import validate_model_for_agent_type

        validate_model_for_agent_type("gemini-decision-2", AgentType.STUDENT_CHOICE_AGENT)
        validate_model_for_agent_type("gemini-helium", AgentType.STUDENT_AGENT)
        with pytest.raises(ValueError, match="only supported"):
            validate_model_for_agent_type("gemini-decision-2", AgentType.STUDENT_AGENT)
        with pytest.raises(ValueError, match="only supported"):
            validate_model_for_agent_type("gemini-decision-2", AgentType.INLINE_FEEDBACK)

    def test_live_model_and_classroom_models_are_mutually_scoped(self):
        from app.models.agent_llm_config import validate_model_for_agent_type

        validate_model_for_agent_type("gemini-live-1", AgentType.GEMINI_LIVE)
        with pytest.raises(ValueError, match="only supported"):
            validate_model_for_agent_type("gemini-live-1", AgentType.STUDENT_AGENT)
        with pytest.raises(ValueError, match="only supported"):
            validate_model_for_agent_type("gemini-helium", AgentType.GEMINI_LIVE)
