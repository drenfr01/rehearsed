"""Seed data for LLM models and default agent-LLM configurations."""

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlmodel import Session, select

from app.models.agent_llm_config import (
    AgentLlmConfig,
    AgentType,
    ThinkingLevel,
    get_allowed_thinking_levels,
)
from app.models.llm_model import LlmModel
from app.services.database import database_service

LLM_MODEL_NAMES = [
    "gemini-helium",
    "gemini-4-neon",
    "gemini-decision-2",
    "gemini-live-1",
    "gemini-3.8-flash-lite-tts",
    "gemini-3.8-flash-tts",
]

DEFAULT_AGENT_LLM_MAP: dict[AgentType, tuple[str, ThinkingLevel]] = {
    AgentType.STUDENT_AGENT: ("gemini-helium", ThinkingLevel.LOW),
    AgentType.STUDENT_CHOICE_AGENT: ("gemini-decision-2", ThinkingLevel.MINIMAL),
    AgentType.VOICE_INGRESS: ("gemini-helium", ThinkingLevel.MINIMAL),
    AgentType.INLINE_FEEDBACK: ("gemini-helium", ThinkingLevel.LOW),
    AgentType.SUMMARY_FEEDBACK: ("gemini-helium", ThinkingLevel.MEDIUM),
    AgentType.GEMINI_LIVE: ("gemini-live-1", ThinkingLevel.MINIMAL),
    AgentType.TTS: ("gemini-3.8-flash-lite-tts", ThinkingLevel.MINIMAL),
}


@dataclass(frozen=True, slots=True)
class _SeedCatalog:
    """Lookup tables of active LLM models used while reconciling agent configs."""

    models_by_name: dict[str, LlmModel]
    models_by_id: dict[int, LlmModel]
    active_model_ids: set[int]


def _ensure_active_models(session: Session, existing_models: list[LlmModel]) -> _SeedCatalog:
    """Insert any missing active LLM models and return name/id lookup maps."""
    models_by_name = {m.name: m for m in existing_models}
    models_by_id = {m.id: m for m in existing_models if m.id is not None}

    for name in LLM_MODEL_NAMES:
        if name in models_by_name:
            continue
        model = LlmModel(name=name)
        session.add(model)
        session.flush()
        models_by_name[name] = model
        if model.id is not None:
            models_by_id[model.id] = model

    active_model_ids = {models_by_name[name].id for name in LLM_MODEL_NAMES}
    return _SeedCatalog(models_by_name=models_by_name, models_by_id=models_by_id, active_model_ids=active_model_ids)


def _reconcile_config(
    session: Session,
    catalog: _SeedCatalog,
    config: AgentLlmConfig | None,
    agent_type: AgentType,
) -> None:
    """Create, remap, or clamp a single AgentLlmConfig row."""
    default_model_name, default_thinking = DEFAULT_AGENT_LLM_MAP[agent_type]
    default_model_id = catalog.models_by_name[default_model_name].id

    if config is None:
        session.add(
            AgentLlmConfig(
                agent_type=agent_type,
                llm_model_id=default_model_id,
                thinking_level=default_thinking,
            )
        )
        return

    if config.llm_model_id not in catalog.active_model_ids:
        config.llm_model_id = default_model_id
        config.thinking_level = default_thinking
        config.updated_at = datetime.now(UTC)
        session.add(config)
        return

    active_model = catalog.models_by_id.get(config.llm_model_id)
    if active_model is None:
        return
    allowed = get_allowed_thinking_levels(active_model.name)
    if config.thinking_level not in allowed:
        config.thinking_level = allowed[0]
        config.updated_at = datetime.now(UTC)
        session.add(config)


def seed_llm_data() -> None:
    """Seed Gemini Helium/Neon models, latency-first thinking defaults, and prune obsolete rows."""
    with Session(database_service.engine) as session:
        existing_models = list(session.exec(select(LlmModel)).all())
        catalog = _ensure_active_models(session, existing_models)
        existing_configs = {c.agent_type: c for c in session.exec(select(AgentLlmConfig)).all()}

        for agent_type in DEFAULT_AGENT_LLM_MAP:
            _reconcile_config(session, catalog, existing_configs.get(agent_type), agent_type)

        session.flush()
        for model in existing_models:
            if model.name not in LLM_MODEL_NAMES:
                session.delete(model)

        session.commit()
