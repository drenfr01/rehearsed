"""Shared fakes and classroom DB seeders for ADK unit and contract tests."""

import json
import uuid
from collections.abc import AsyncGenerator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from google import genai
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.cloud.modelarmor_v1 import (
    FilterMatchState,
    FilterResult,
    InvocationResult,
    PiAndJailbreakFilterResult,
    SanitizationResult,
    SanitizeModelResponseResponse,
    SanitizeUserPromptResponse,
)
from google.genai import types
from pydantic import ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import Agent, AgentPersonality, AgentVoice
from app.models.agent_llm_config import AgentLlmConfig, AgentType, ThinkingLevel
from app.models.feedback import Feedback, FeedbackType
from app.models.llm_model import LlmModel
from app.models.scenario import Scenario
from app.models.simulation import OrchestratorBackend, SimulationMode, SimulationSession
from app.models.user import User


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


def make_mock_model_armor_client(*, block_input: bool) -> MagicMock:
    """Build a mocked ``ModelArmorAsyncClient`` returning allow or block verdicts."""
    match_state = FilterMatchState.MATCH_FOUND if block_input else FilterMatchState.NO_MATCH_FOUND
    result = SanitizationResult(
        invocation_result=InvocationResult.SUCCESS,
        filter_match_state=match_state,
        filter_results={
            "pi_and_jailbreak": FilterResult(
                pi_and_jailbreak_filter_result=PiAndJailbreakFilterResult(match_state=match_state)
            )
        },
    )
    client = MagicMock()
    client.sanitize_user_prompt = AsyncMock(return_value=SanitizeUserPromptResponse(sanitization_result=result))
    client.sanitize_model_response = AsyncMock(return_value=SanitizeModelResponseResponse(sanitization_result=result))
    return client


def make_mock_genai_client(
    feedback_text: str | None = None,
    *,
    raise_error: Exception | None = None,
) -> MagicMock:
    """Build a mocked ``genai.Client`` for router, summary, and inline feedback calls."""
    client = MagicMock(spec=genai.Client)
    client.aio = MagicMock()
    client.aio.models = MagicMock()
    if raise_error is not None:
        client.aio.models.generate_content = AsyncMock(side_effect=raise_error)
    else:
        payload = feedback_text or json.dumps({"feedback_items": ["Great probing question!"]})
        client.aio.models.generate_content = AsyncMock(return_value=SimpleNamespace(text=payload))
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
