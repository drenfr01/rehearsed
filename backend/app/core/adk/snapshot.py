"""Frozen scenario and LLM configuration snapshot hydration for ADK turns."""

from typing import Any

from app.core.adk.types import (
    AgentRuntimeConfig,
    InlineFeedbackConfig,
    ScenarioTurnSnapshot,
    StudentProfile,
)
from app.core.config import compute_research_subject_id, settings
from app.core.domain import TurnRequest
from app.models.agent_llm_config import ThinkingLevel
from app.models.feedback import FeedbackType
from app.models.simulation import SimulationSession
from app.services.database.base import DatabaseService
from app.services.database.uow import UnitOfWork


def _map_student_profile(agent: Any) -> StudentProfile:
    """Convert an ORM ``Agent`` row into an immutable ``StudentProfile``."""
    personality_desc = agent.agent_personality.personality_description if agent.agent_personality else ""
    voice_name = agent.voice.voice_name if agent.voice else ""
    return StudentProfile(
        id=agent.id,
        name=agent.name,
        objective=agent.objective,
        instructions=agent.instructions,
        constraints=agent.constraints,
        context=agent.context,
        personality_description=personality_desc,
        voice_name=voice_name,
        display_text_color=agent.display_text_color,
    )


def _map_inline_feedback(row: Any | None) -> InlineFeedbackConfig | None:
    """Convert an optional ORM ``Feedback`` row into an ``InlineFeedbackConfig``."""
    if row is None:
        return None
    return InlineFeedbackConfig(
        objective=row.objective,
        instructions=row.instructions,
        constraints=row.constraints,
        context=row.context,
        output_format=row.output_format or "",
    )


def _map_agent_configs(raw_configs: dict[str, dict[str, str]]) -> dict[str, AgentRuntimeConfig]:
    """Convert repository config snapshot dict into typed ``AgentRuntimeConfig`` map."""
    return {
        role: AgentRuntimeConfig(
            model_name=cfg["model_name"],
            thinking_level=ThinkingLevel(cfg["thinking_level"]),
        )
        for role, cfg in raw_configs.items()
    }


def _inline_feedback_from_snapshot(data: dict[str, Any] | None) -> InlineFeedbackConfig | None:
    """Hydrate ``InlineFeedbackConfig`` from a frozen ``feedback.inline`` snapshot dict."""
    if not isinstance(data, dict):
        return None
    return InlineFeedbackConfig(
        objective=str(data.get("objective", "")),
        instructions=str(data.get("instructions", "")),
        constraints=str(data.get("constraints", "")),
        context=str(data.get("context", "")),
        output_format=str(data.get("output_format") or ""),
    )


def _hydrate_from_run_snapshot(
    run: SimulationSession,
    raw_configs: dict[str, dict[str, str]],
) -> ScenarioTurnSnapshot | None:
    """Build ``ScenarioTurnSnapshot`` from ``run.scenario_snapshot`` when populated."""
    snap = run.scenario_snapshot or {}
    scenario_data = snap.get("scenario")
    agents_data = snap.get("agents")
    if not isinstance(scenario_data, dict) or not isinstance(agents_data, list) or not agents_data:
        return None
    students = tuple(
        StudentProfile(
            id=str(item["id"]),
            name=str(item["name"]),
            objective=str(item.get("objective", "")),
            instructions=str(item.get("instructions", "")),
            constraints=str(item.get("constraints", "")),
            context=str(item.get("context", "")),
            personality_description=str(item.get("personality", "")),
            voice_name=str(item.get("voice", "")),
            display_text_color=str(item.get("display_text_color", "")),
        )
        for item in agents_data
    )
    raw_feedback = snap.get("feedback")
    feedback_data = raw_feedback if isinstance(raw_feedback, dict) else {}
    return ScenarioTurnSnapshot(
        scenario_id=int(scenario_data.get("id", run.scenario_id or 0)),
        scenario_name=str(scenario_data.get("name", "")),
        whiteboard_enabled=bool(scenario_data.get("whiteboard_enabled", False)),
        in_the_moment_feedback_enabled=bool(scenario_data.get("in_the_moment_feedback_enabled", False)),
        students=students,
        agent_configs=_map_agent_configs(raw_configs),
        research_subject_id=run.research_subject_id,
        app_version=run.app_version,
        prompt_template_version=run.prompt_template_version,
        representation_rules=str(scenario_data.get("representation_rules") or ""),
        inline_feedback_config=_inline_feedback_from_snapshot(feedback_data.get("inline")),
    )


async def _load_from_live_tables(
    uow: UnitOfWork,
    request: TurnRequest,
    run: SimulationSession | None,
    raw_configs: dict[str, dict[str, str]],
) -> ScenarioTurnSnapshot:
    """Fallback snapshot loader for runs without frozen ``scenario_snapshot`` (e.g. evals)."""
    scenario = await uow.scenarios.get_scenario(request.scenario_id)
    if scenario is None:
        raise ValueError(f"Scenario {request.scenario_id} not found")
    agents = await uow.agents.get_agents_by_scenario(request.scenario_id)
    inline_row = await uow.feedback.get_feedback_by_type(FeedbackType.INLINE, request.scenario_id)
    students = tuple(_map_student_profile(agent) for agent in agents)
    if not students:
        raise ValueError(f"Scenario {request.scenario_id} has no student agents configured")
    subject_id = run.research_subject_id if run is not None else compute_research_subject_id(request.user_id)
    return ScenarioTurnSnapshot(
        scenario_id=request.scenario_id,
        scenario_name=scenario.name,
        whiteboard_enabled=scenario.whiteboard_enabled,
        in_the_moment_feedback_enabled=scenario.in_the_moment_feedback_enabled,
        students=students,
        agent_configs=_map_agent_configs(raw_configs),
        research_subject_id=subject_id,
        app_version=run.app_version if run is not None else settings.APP_VERSION,
        prompt_template_version=run.prompt_template_version if run is not None else settings.PROMPT_TEMPLATE_VERSION,
        representation_rules=scenario.representation_rules or "",
        inline_feedback_config=_map_inline_feedback(inline_row),
        has_persisted_run=run is not None,
    )


async def load_turn_snapshot(database_service: DatabaseService, request: TurnRequest) -> ScenarioTurnSnapshot:
    """Execute a short Tx 1 read loading frozen run snapshot and live LLM config."""
    async with database_service.unit_of_work() as uow:
        run = await uow.simulation_sessions.get_run(request.run_id)
        raw_configs = await uow.agent_llm_config.get_config_snapshot()
        if run is not None:
            hydrated = _hydrate_from_run_snapshot(run, raw_configs)
            if hydrated is not None:
                return hydrated
        return await _load_from_live_tables(uow, request, run, raw_configs)
