"""Shared fakes and classroom DB seeders for ADK unit and contract tests."""

import json
import uuid
from collections.abc import AsyncGenerator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from google import genai
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import decisions as genai_decisions
from google.genai import types
from pydantic import ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession
from yaml import safe_load

from app.core.adk.types import InlineFeedbackConfig, StudentProfile
from app.models.agent import Agent, AgentPersonality, AgentVoice
from app.models.agent_llm_config import AgentLlmConfig, AgentType, ThinkingLevel
from app.models.feedback import Feedback, FeedbackType
from app.models.llm_model import LlmModel
from app.models.scenario import Scenario
from app.models.simulation import OrchestratorBackend, SimulationMode, SimulationSession
from app.models.user import User

_SEED_DATA_DIR = Path(__file__).resolve().parents[2] / "app" / "seed_data"


def load_seed_student_profiles(scenario_name: str = "Systems of Linear Equations") -> tuple[StudentProfile, ...]:
    """Load real seeded ``StudentProfile`` personas for ``scenario_name`` from YAML."""
    raw_agents = safe_load((_SEED_DATA_DIR / "agent_data.yaml").read_text(encoding="utf-8"))
    profiles = [
        StudentProfile(
            id=str(entry["id"]),
            name=str(entry["name"]),
            objective=str(entry.get("objective", "")),
            instructions=str(entry.get("instructions", "")),
            constraints=str(entry.get("constraints", "")),
            context=str(entry.get("context", "")),
            personality_description=str(entry.get("agent_personality_name", "Default Student Personality")),
            voice_name=str(entry.get("voice_name", "")),
            display_text_color=str(entry.get("display_text_color", "")),
        )
        for entry in raw_agents
        if entry.get("scenario_name") == scenario_name
    ]
    if not profiles:
        raise ValueError(f"No seeded student agents found for scenario '{scenario_name}'")
    return tuple(profiles)


def load_seed_inline_feedback_config(scenario_name: str = "Systems of Linear Equations") -> InlineFeedbackConfig:
    """Load real seeded inline coaching feedback config for ``scenario_name`` from YAML."""
    common = safe_load((_SEED_DATA_DIR / "feedback_data_common.yaml").read_text(encoding="utf-8"))["inline"]
    specific_rows = safe_load((_SEED_DATA_DIR / "feedback_data_scenario_specific.yaml").read_text(encoding="utf-8"))
    specific = next(
        (
            row
            for row in specific_rows
            if row.get("scenario_name") == scenario_name and row.get("feedback_type") == "inline"
        ),
        None,
    )
    if specific is None:
        raise ValueError(f"No seeded inline feedback found for scenario '{scenario_name}'")
    return InlineFeedbackConfig(
        objective=str(common.get("objective", "")),
        instructions=str(common.get("instructions", "")),
        constraints=str(common.get("constraints", "")),
        context=str(specific.get("context", "")),
        output_format=str(specific.get("output_format", "")),
    )


class CallTracker:
    """Mutable call counter immune to Pydantic list-field copying."""

    def __init__(self) -> None:
        self.count = 0


class FakeStudentLlm(BaseLlm):
    """Minimal fake ADK LLM yielding optional partial deltas and a final reply."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    reply_chunks: list[str]
    tracker: CallTracker

    async def generate_content_async(
        self,
        llm_request: LlmRequest,
        stream: bool = False,
    ) -> AsyncGenerator[LlmResponse]:
        del llm_request, stream
        self.tracker.count += 1
        usage = types.GenerateContentResponseUsageMetadata(
            prompt_token_count=42,
            candidates_token_count=12,
            thoughts_token_count=5,
            cached_content_token_count=20,
        )
        for chunk in self.reply_chunks:
            yield LlmResponse(
                content=types.Content(role="model", parts=[types.Part(text=chunk)]),
                partial=True,
                usage_metadata=usage,
            )
        full_text = "".join(self.reply_chunks)
        yield LlmResponse(
            content=types.Content(role="model", parts=[types.Part(text=full_text)]),
            partial=False,
            turn_complete=True,
            usage_metadata=usage,
        )


def make_decision_response(choice: str, *, confidence: float = 0.95) -> genai_decisions.CreateDecisionResponse:
    """Build a typed ``CreateDecisionResponse`` for Decisions API router tests."""
    return genai_decisions.CreateDecisionResponse(
        answers={
            "answering_student": genai_decisions.ChoiceAnswer(
                type="choice",
                choice=choice,
                confidence=confidence,
                probabilities={choice: confidence},
            )
        }
    )


def make_mock_genai_client(
    feedback_text: str | None = None,
    *,
    decision_choice: str = "student_1_ash",
    raise_error: Exception | None = None,
) -> MagicMock:
    """Build a mocked ``genai.Client`` for Decisions router, generative router, and inline feedback."""
    client = MagicMock(spec=genai.Client)
    client.aio = MagicMock()
    client.aio.models = MagicMock()
    client.aio.decisions = MagicMock()
    if raise_error is not None:
        client.aio.models.generate_content = AsyncMock(side_effect=raise_error)
        client.aio.decisions.create = AsyncMock(side_effect=raise_error)
    else:
        payload = feedback_text or json.dumps({"feedback_items": ["Great probing question!"]})
        client.aio.models.generate_content = AsyncMock(return_value=SimpleNamespace(text=payload))
        client.aio.decisions.create = AsyncMock(return_value=make_decision_response(decision_choice))
    return client


async def seed_classroom(
    db_session: AsyncSession,
    test_user: User,
    *,
    whiteboard_enabled: bool = False,
    feedback_enabled: bool = True,
    with_snapshot: bool = False,
) -> tuple[Scenario, SimulationSession, Agent]:
    """Create a scenario, student, voice, inline feedback config, LLM config, and run."""
    llm_model = LlmModel(name="gemini-helium", is_active=True)
    db_session.add(llm_model)
    await db_session.flush()

    db_session.add_all(
        [
            AgentLlmConfig(
                agent_type=AgentType.STUDENT_AGENT,
                llm_model_id=llm_model.id,
                thinking_level=ThinkingLevel.LOW,
            ),
            AgentLlmConfig(
                agent_type=AgentType.STUDENT_CHOICE_AGENT,
                llm_model_id=llm_model.id,
                thinking_level=ThinkingLevel.MINIMAL,
            ),
            AgentLlmConfig(
                agent_type=AgentType.INLINE_FEEDBACK,
                llm_model_id=llm_model.id,
                thinking_level=ThinkingLevel.LOW,
            ),
            AgentLlmConfig(
                agent_type=AgentType.SUMMARY_FEEDBACK,
                llm_model_id=llm_model.id,
                thinking_level=ThinkingLevel.MEDIUM,
            ),
        ]
    )

    scenario = Scenario(
        name="Systems of Linear Equations",
        description="Graphing linear systems",
        overview="Overview",
        system_instructions="Sys",
        initial_prompt="Init",
        teaching_objectives="Obj",
        whiteboard_enabled=whiteboard_enabled,
        in_the_moment_feedback_enabled=feedback_enabled,
    )
    personality = AgentPersonality(name="Curious", personality_description="Thinks aloud")
    voice = AgentVoice(voice_name="Kore")
    db_session.add_all([scenario, personality, voice])
    await db_session.flush()

    student = Agent(
        id="student_1_ash",
        name="Ash",
        scenario_id=scenario.id,
        agent_personality_id=personality.id,
        voice_id=voice.id,
        display_text_color="#123456",
        objective="Explore slopes",
        instructions="Speak briefly",
        constraints="One sentence",
        context="Algebra",
    )
    db_session.add(student)

    inline_fb = Feedback(
        feedback_type=FeedbackType.INLINE,
        scenario_id=scenario.id,
        objective="Coach teacher",
        instructions="Give concise notes",
        constraints="Be kind",
        context="Algebra",
    )
    summary_fb = Feedback(
        feedback_type=FeedbackType.SUMMARY,
        scenario_id=scenario.id,
        objective="Summarize lesson",
        instructions="Provide strengths and growth areas",
        constraints="Be concise",
        context="Algebra",
    )
    db_session.add_all([inline_fb, summary_fb])

    snapshot = (
        {
            "scenario": {
                "id": scenario.id,
                "name": scenario.name,
                "whiteboard_enabled": whiteboard_enabled,
                "in_the_moment_feedback_enabled": feedback_enabled,
                "representation_rules": "",
            },
            "agents": [
                {
                    "id": student.id,
                    "name": student.name,
                    "personality": personality.personality_description,
                    "voice": voice.voice_name,
                    "display_text_color": student.display_text_color,
                    "objective": student.objective,
                    "instructions": student.instructions,
                    "constraints": student.constraints,
                    "context": student.context,
                }
            ],
            "feedback": {
                "inline": {
                    "objective": inline_fb.objective,
                    "instructions": inline_fb.instructions,
                    "constraints": inline_fb.constraints,
                    "context": inline_fb.context,
                    "output_format": "",
                },
                "summary": {
                    "objective": summary_fb.objective,
                    "instructions": summary_fb.instructions,
                    "constraints": summary_fb.constraints,
                    "context": summary_fb.context,
                    "output_format": "",
                },
            },
        }
        if with_snapshot
        else {}
    )

    run = SimulationSession(
        id=str(uuid.uuid4()),
        user_id=test_user.id,
        scenario_id=scenario.id,
        mode=SimulationMode.CLASSROOM,
        orchestrator_backend=OrchestratorBackend.ADK,
        scenario_snapshot=snapshot,
        research_subject_id="subj_test_0001",
        app_version="test-v1",
        prompt_template_version="p-v1",
    )
    db_session.add(run)
    await db_session.commit()
    return scenario, run, student


async def seed_real_classroom(
    db_session: AsyncSession,
    test_user: User,
    *,
    scenario_name: str = "Systems of Linear Equations",
    router_model_name: str = "gemini-decision-2",
    whiteboard_enabled: bool = False,
    feedback_enabled: bool = True,
) -> tuple[Scenario, SimulationSession, list[Agent]]:
    """Seed a full 3-student classroom from real YAML scenario, student, and feedback prompts."""
    helium_model = LlmModel(name="gemini-helium", is_active=True)
    router_model = LlmModel(name=router_model_name, is_active=True) if router_model_name != "gemini-helium" else None
    db_session.add(helium_model)
    if router_model is not None:
        db_session.add(router_model)
    await db_session.flush()
    router_model_id = router_model.id if router_model is not None else helium_model.id

    db_session.add_all(
        [
            AgentLlmConfig(
                agent_type=AgentType.STUDENT_AGENT,
                llm_model_id=helium_model.id,
                thinking_level=ThinkingLevel.LOW,
            ),
            AgentLlmConfig(
                agent_type=AgentType.STUDENT_CHOICE_AGENT,
                llm_model_id=router_model_id,
                thinking_level=ThinkingLevel.MINIMAL,
            ),
            AgentLlmConfig(
                agent_type=AgentType.INLINE_FEEDBACK,
                llm_model_id=helium_model.id,
                thinking_level=ThinkingLevel.LOW,
            ),
            AgentLlmConfig(
                agent_type=AgentType.SUMMARY_FEEDBACK,
                llm_model_id=helium_model.id,
                thinking_level=ThinkingLevel.MEDIUM,
            ),
        ]
    )

    raw_scenarios = safe_load((_SEED_DATA_DIR / "scenario_data.yaml").read_text(encoding="utf-8"))
    scenario_yaml = next(row for row in raw_scenarios if row["name"] == scenario_name)
    scenario = Scenario(
        name=scenario_yaml["name"],
        description=scenario_yaml["description"],
        overview=scenario_yaml["overview"],
        system_instructions=scenario_yaml["system_instructions"],
        initial_prompt=scenario_yaml["initial_prompt"],
        teaching_objectives=scenario_yaml["teaching_objectives"],
        whiteboard_enabled=whiteboard_enabled,
        in_the_moment_feedback_enabled=feedback_enabled,
    )
    personality = AgentPersonality(
        name="Default Student Personality",
        personality_description="Engaged classroom student sharing mathematical thinking.",
    )
    db_session.add_all([scenario, personality])
    await db_session.flush()

    profiles = load_seed_student_profiles(scenario_name)
    voices_by_name: dict[str, AgentVoice] = {}
    for profile in profiles:
        if profile.voice_name and profile.voice_name not in voices_by_name:
            voice = AgentVoice(voice_name=profile.voice_name)
            db_session.add(voice)
            voices_by_name[profile.voice_name] = voice
    await db_session.flush()

    agents: list[Agent] = []
    for profile in profiles:
        voice = voices_by_name.get(profile.voice_name)
        agent = Agent(
            id=profile.id,
            name=profile.name,
            scenario_id=scenario.id,
            agent_personality_id=personality.id,
            voice_id=voice.id if voice is not None else None,
            display_text_color=profile.display_text_color,
            objective=profile.objective,
            instructions=profile.instructions,
            constraints=profile.constraints,
            context=profile.context,
        )
        db_session.add(agent)
        agents.append(agent)

    inline_cfg = load_seed_inline_feedback_config(scenario_name)
    db_session.add(
        Feedback(
            feedback_type=FeedbackType.INLINE,
            scenario_id=scenario.id,
            objective=inline_cfg.objective,
            instructions=inline_cfg.instructions,
            constraints=inline_cfg.constraints,
            context=inline_cfg.context,
            output_format=inline_cfg.output_format,
        )
    )
    run = SimulationSession(
        id=str(uuid.uuid4()),
        user_id=test_user.id,
        scenario_id=scenario.id,
        mode=SimulationMode.CLASSROOM,
        orchestrator_backend=OrchestratorBackend.ADK,
        scenario_snapshot={},
        research_subject_id="subj_test_real_0001",
        app_version="test-v1",
        prompt_template_version="p-v1",
    )
    db_session.add(run)
    await db_session.commit()
    return scenario, run, agents
