"""Seed data for LLM models and default agent-LLM configurations."""

from datetime import UTC, datetime

from sqlmodel import Session, select

from app.models.agent_llm_config import AgentLlmConfig, AgentType
from app.models.llm_model import LlmModel
from app.services.database import database_service

LLM_MODEL_NAMES = [
    "gemini-4-carbon",
    "gemini-4-neon",
    "gemini-4-hydrogen",
]

DEFAULT_AGENT_LLM_MAP = {
    AgentType.STUDENT_AGENT: "gemini-4-hydrogen",
    AgentType.STUDENT_CHOICE_AGENT: "gemini-4-hydrogen",
    AgentType.INLINE_FEEDBACK: "gemini-4-hydrogen",
    AgentType.SUMMARY_FEEDBACK: "gemini-4-hydrogen",
}


def seed_llm_data():
    """Seed Gemini 4 LLM models, update obsolete configs, and remove prior generation models."""
    with Session(database_service.engine) as session:
        existing_models = list(session.exec(select(LlmModel)).all())
        models_by_name = {m.name: m for m in existing_models}

        # Ensure all current Gemini 4 models exist
        for name in LLM_MODEL_NAMES:
            if name not in models_by_name:
                model = LlmModel(name=name)
                session.add(model)
                session.flush()
                models_by_name[name] = model

        active_model_ids = {models_by_name[name].id for name in LLM_MODEL_NAMES}

        # Ensure each agent type points to an active model (remapping obsolete models to defaults)
        existing_configs = {
            c.agent_type: c for c in session.exec(select(AgentLlmConfig)).all()
        }
        for agent_type, default_model_name in DEFAULT_AGENT_LLM_MAP.items():
            default_model_id = models_by_name[default_model_name].id
            config = existing_configs.get(agent_type)
            if config is None:
                session.add(
                    AgentLlmConfig(
                        agent_type=agent_type,
                        llm_model_id=default_model_id,
                    )
                )
            elif config.llm_model_id not in active_model_ids:
                config.llm_model_id = default_model_id
                config.updated_at = datetime.now(UTC)
                session.add(config)

        session.flush()

        # Remove prior-generation models no longer in LLM_MODEL_NAMES
        for model in existing_models:
            if model.name not in LLM_MODEL_NAMES:
                session.delete(model)

        session.commit()
