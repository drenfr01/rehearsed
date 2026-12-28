"""ADK custom ``BaseAgent`` coordinating per-turn student routing and response generation."""

from collections.abc import AsyncGenerator, Callable
from typing import Any

from google import genai
from google.adk.agents import BaseAgent, LlmAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event
from google.adk.models.base_llm import BaseLlm
from google.adk.planners import BuiltInPlanner
from google.genai import types
from pydantic import ConfigDict, Field

from app.core.adk.models import ConfiguredGemini, build_thinking_config
from app.core.adk.prompts import build_student_system_instruction, strip_historical_images_callback
from app.core.adk.routing import fast_path_select_student, route_student_with_llm
from app.core.adk.types import (
    AgentRuntimeConfig,
    HistorySummary,
    RoutingDecision,
    ScenarioTurnSnapshot,
    StudentProfile,
)
from app.core.config import settings
from app.core.logging import logger
from app.core.whiteboard.schemas import build_turn_response_schema
from app.models.agent_llm_config import AgentType, ThinkingLevel
from app.models.simulation import TurnStatus

GeminiModelFactory = Callable[[str, genai.Client], BaseLlm]


def _default_model_factory(model_name: str, client: genai.Client) -> BaseLlm:
    """Construct a ``ConfiguredGemini`` instance bound to ``client``."""
    return ConfiguredGemini(model=model_name, client=client)


def _extract_latest_user_text(ctx: InvocationContext) -> str:
    """Extract concatenated text from the invocation's ``user_content``."""
    if ctx.user_content is None or not ctx.user_content.parts:
        return ""
    texts = [part.text for part in ctx.user_content.parts if part.text]
    return " ".join(texts).strip()


def _extract_recent_history(ctx: InvocationContext) -> list[HistorySummary]:
    """Summarize prior text events in the ADK session for compact routing prompts."""
    summaries: list[HistorySummary] = []
    for event in ctx.session.events:
        if not event.content or not event.content.parts:
            continue
        text = " ".join(part.text for part in event.content.parts if part.text).strip()
        if not text:
            continue
        speaker = "Teacher" if event.author == "user" else event.author
        summaries.append(HistorySummary(speaker=speaker, text=text))
    return summaries


def _resolve_agent_config(snapshot: ScenarioTurnSnapshot, agent_type: AgentType) -> AgentRuntimeConfig:
    """Look up DB-configured model and thinking level for ``agent_type`` with safe fallbacks."""
    cfg = snapshot.agent_configs.get(agent_type.value)
    if cfg is not None:
        return cfg
    fallback_model = (
        settings.LLM_ANSWERING_STUDENT_MODEL if agent_type == AgentType.STUDENT_CHOICE_AGENT else settings.LLM_MODEL
    )
    default_level = ThinkingLevel.MINIMAL if agent_type == AgentType.STUDENT_CHOICE_AGENT else ThinkingLevel.LOW
    return AgentRuntimeConfig(model_name=fallback_model, thinking_level=default_level)


def _student_agent_name(student: StudentProfile) -> str:
    """Normalize a student ID into a valid ADK agent identifier."""
    sanitized = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in student.id)
    if not sanitized or sanitized[0].isdigit():
        return f"student_{sanitized}"
    return sanitized


def _annotate_event(event: Event, *, turn_id: str, selected_student_id: str, is_blocked: bool) -> Event:
    """Attach turn metadata to emitted ADK events for downstream replay and telemetry."""
    metadata = dict(event.custom_metadata or {})
    metadata["parent_turn_id"] = turn_id
    metadata["selected_student_id"] = selected_student_id
    metadata["turn_status"] = TurnStatus.BLOCKED.value if is_blocked else TurnStatus.COMPLETED.value
    event.custom_metadata = metadata
    return event


class ClassroomTurnAgent(BaseAgent):
    """Per-turn coordinator that routes to one student ``LlmAgent`` and streams its reply."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    snapshot: ScenarioTurnSnapshot
    turn_id: str
    target_agent_id: str | None = None
    active_element_ids: tuple[str, ...] = ()
    genai_client: genai.Client
    model_factory: GeminiModelFactory = Field(default=_default_model_factory)
    last_routing: RoutingDecision | None = None
    last_history: list[HistorySummary] = Field(default_factory=list)

    async def _select_student(self, ctx: InvocationContext, teacher_text: str) -> RoutingDecision:
        """Pick the responding student via 0 ms fast path or enum-constrained LLM router."""
        fast = fast_path_select_student(
            teacher_text,
            self.snapshot.students,
            target_agent_id=self.target_agent_id,
        )
        if fast is not None:
            logger.info("adk_student_routed", student_id=fast.id, router_ms=0.0, used_fast_path=True)
            return RoutingDecision(selected_student=fast, router_ms=0.0, used_fast_path=True)

        router_cfg = _resolve_agent_config(self.snapshot, AgentType.STUDENT_CHOICE_AGENT)
        return await route_student_with_llm(
            client=self.genai_client,
            model_name=router_cfg.model_name,
            teacher_text=teacher_text,
            students=self.snapshot.students,
            recent_history=self.last_history,
            thinking_level=router_cfg.thinking_level,
        )

    def _build_student_agent(self, student: StudentProfile) -> LlmAgent:
        """Construct the selected student's ``LlmAgent`` with DB-configured model and planner."""
        student_cfg = _resolve_agent_config(self.snapshot, AgentType.STUDENT_AGENT)
        max_output_tokens = (
            settings.MAX_OUTPUT_TOKENS_STUDENT_WHITEBOARD
            if self.snapshot.whiteboard_enabled
            else settings.MAX_OUTPUT_TOKENS_STUDENT
        )
        instruction = build_student_system_instruction(
            student,
            representation_rules=self.snapshot.representation_rules,
        )
        planner = BuiltInPlanner(
            thinking_config=build_thinking_config(student_cfg.thinking_level, include_thoughts=False)
        )
        model = self.model_factory(student_cfg.model_name, self.genai_client)
        gen_config_kwargs: dict[str, Any] = {
            "temperature": settings.DEFAULT_LLM_TEMPERATURE,
            "max_output_tokens": max_output_tokens,
        }
        if self.snapshot.whiteboard_enabled:
            gen_config_kwargs["response_mime_type"] = "application/json"
            gen_config_kwargs["response_json_schema"] = build_turn_response_schema(self.active_element_ids)
        return LlmAgent(
            name=_student_agent_name(student),
            model=model,
            instruction=instruction,
            planner=planner,
            disallow_transfer_to_parent=True,
            disallow_transfer_to_peers=True,
            before_model_callback=strip_historical_images_callback,
            generate_content_config=types.GenerateContentConfig(**gen_config_kwargs),
        )

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event]:
        """Route the turn, invoke the selected student agent, and annotate emitted events."""
        teacher_text = _extract_latest_user_text(ctx)
        self.last_history = _extract_recent_history(ctx)
        decision = await self._select_student(ctx, teacher_text)
        self.last_routing = decision

        student_agent = self._build_student_agent(decision.selected_student)
        async for event in student_agent.run_async(ctx):
            blocked = bool(event.custom_metadata and event.custom_metadata.get("model_armor_blocked"))
            yield _annotate_event(
                event,
                turn_id=self.turn_id,
                selected_student_id=decision.selected_student.id,
                is_blocked=blocked,
            )
            if blocked:
                return
