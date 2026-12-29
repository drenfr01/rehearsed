"""Stateless ADK classroom turn agent, student builders, and immutable metadata plugin."""

from collections.abc import AsyncGenerator, Callable
from enum import StrEnum

from google import genai
from google.adk.agents import BaseAgent, LlmAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions
from google.adk.models.base_llm import BaseLlm
from google.adk.planners import BuiltInPlanner
from google.adk.plugins.base_plugin import BasePlugin
from google.genai import types
from pydantic import ConfigDict, Field

from app.core.adk.models import ConfiguredGemini, build_thinking_config
from app.core.adk.prompts import build_student_system_instruction, strip_historical_images_callback
from app.core.adk.routing import fast_path_select_student, route_student_with_llm
from app.core.adk.types import (
    HistorySummary,
    RoutingDecision,
    ScenarioTurnSnapshot,
    StudentProfile,
    resolve_agent_config,
)
from app.core.config import settings
from app.core.logging import logger
from app.models.agent_llm_config import AgentType
from app.models.simulation import TurnStatus

GeminiModelFactory = Callable[[str, genai.Client], BaseLlm]

ROUTING_METADATA_KEY = "classroom_routing"


class TurnStateKey(StrEnum):
    """Invocation-scoped ``temp:*`` ADK state keys for a single classroom turn."""

    TURN_ID = "temp:turn_id"
    TARGET_AGENT_ID = "temp:target_agent_id"
    SELECTED_STUDENT_ID = "temp:selected_student_id"
    ROUTER_MS = "temp:router_ms"
    USED_FAST_PATH = "temp:used_fast_path"


def _default_model_factory(model_name: str, client: genai.Client) -> BaseLlm:
    """Construct a ``ConfiguredGemini`` instance bound to ``client``."""
    return ConfiguredGemini(model=model_name, client=client)


def extract_non_thought_text(parts: list[types.Part] | None) -> str:
    """Concatenate visible text parts, excluding Gemini thought parts."""
    if not parts:
        return ""
    return "".join(part.text for part in parts if part.text and not getattr(part, "thought", False))


def _extract_latest_user_text(ctx: InvocationContext) -> str:
    """Extract concatenated text from the invocation's ``user_content``."""
    if ctx.user_content is None:
        return ""
    return extract_non_thought_text(ctx.user_content.parts).strip()


def extract_recent_history(events: list[Event]) -> list[HistorySummary]:
    """Summarize prior visible text events in the ADK session for compact routing prompts."""
    summaries: list[HistorySummary] = []
    for event in events:
        if not event.content or not event.content.parts:
            continue
        text = extract_non_thought_text(event.content.parts).strip()
        if not text:
            continue
        speaker = "Teacher" if event.author == "user" else event.author
        summaries.append(HistorySummary(speaker=speaker, text=text))
    return summaries


def _student_agent_name(student: StudentProfile) -> str:
    """Normalize a student ID into a valid ADK agent identifier."""
    sanitized = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in student.id)
    if not sanitized or sanitized[0].isdigit():
        return f"student_{sanitized}"
    return sanitized


def _build_student_agent_names(students: tuple[StudentProfile, ...]) -> dict[str, str]:
    """Assign unique valid ADK agent names to every student in a scenario."""
    used: set[str] = set()
    mapping: dict[str, str] = {}
    for student in students:
        base_name = _student_agent_name(student)
        candidate = base_name
        suffix = 2
        while candidate in used:
            candidate = f"{base_name}_{suffix}"
            suffix += 1
        used.add(candidate)
        mapping[student.id] = candidate
    return mapping


def build_student_agent(
    student: StudentProfile,
    *,
    agent_name: str,
    snapshot: ScenarioTurnSnapshot,
    genai_client: genai.Client,
    model_factory: GeminiModelFactory = _default_model_factory,
) -> LlmAgent:
    """Construct a student ``LlmAgent`` with DB-configured model, planner, and static prompt."""
    student_cfg = resolve_agent_config(snapshot.agent_configs, AgentType.STUDENT_AGENT)
    max_output_tokens = (
        settings.MAX_OUTPUT_TOKENS_STUDENT_WHITEBOARD
        if snapshot.whiteboard_enabled
        else settings.MAX_OUTPUT_TOKENS_STUDENT
    )
    instruction = build_student_system_instruction(
        student,
        representation_rules=snapshot.representation_rules,
    )
    planner = BuiltInPlanner(thinking_config=build_thinking_config(student_cfg.thinking_level, include_thoughts=False))
    return LlmAgent(
        name=agent_name,
        model=model_factory(student_cfg.model_name, genai_client),
        instruction=instruction,
        planner=planner,
        disallow_transfer_to_parent=True,
        disallow_transfer_to_peers=True,
        before_model_callback=strip_historical_images_callback,
        generate_content_config=types.GenerateContentConfig(
            temperature=settings.DEFAULT_LLM_TEMPERATURE,
            max_output_tokens=max_output_tokens,
        ),
    )


class TurnMetadataPlugin(BasePlugin):
    """Attaches turn metadata to emitted student events without mutating them in place."""

    def __init__(self, *, turn_agent_name: str = "classroom_turn_agent") -> None:
        """Initialize the metadata plugin scoping out user and coordinator events."""
        super().__init__(name="classroom_turn_metadata")
        self._turn_agent_name = turn_agent_name

    async def on_event_callback(self, *, invocation_context: InvocationContext, event: Event) -> Event | None:
        """Return a copied event annotated with ``parent_turn_id`` and ``selected_student_id``."""
        if event.author in ("user", self._turn_agent_name):
            return None
        state = invocation_context.session.state
        turn_id = state.get(TurnStateKey.TURN_ID)
        selected_id = state.get(TurnStateKey.SELECTED_STUDENT_ID)
        if not turn_id or not selected_id:
            return None
        metadata = {
            **(event.custom_metadata or {}),
            "parent_turn_id": str(turn_id),
            "selected_student_id": str(selected_id),
            "turn_status": TurnStatus.COMPLETED.value,
        }
        return event.model_copy(update={"custom_metadata": metadata})


class ClassroomTurnAgent(BaseAgent):
    """Stateless per-turn coordinator dispatching to one registered student ``sub_agent``."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    snapshot: ScenarioTurnSnapshot
    genai_client: genai.Client
    student_agent_names: dict[str, str] = Field(default_factory=dict)

    async def _select_student(
        self,
        teacher_text: str,
        *,
        target_agent_id: str | None,
        recent_history: list[HistorySummary],
    ) -> RoutingDecision:
        """Pick the responding student via 0 ms fast path or enum-constrained LLM router."""
        fast = fast_path_select_student(
            teacher_text,
            self.snapshot.students,
            target_agent_id=target_agent_id,
        )
        if fast is not None:
            logger.info("adk_student_routed", student_id=fast.id, router_ms=0.0, used_fast_path=True)
            return RoutingDecision(selected_student=fast, router_ms=0.0, used_fast_path=True)

        router_cfg = resolve_agent_config(self.snapshot.agent_configs, AgentType.STUDENT_CHOICE_AGENT)
        return await route_student_with_llm(
            client=self.genai_client,
            model_name=router_cfg.model_name,
            teacher_text=teacher_text,
            students=self.snapshot.students,
            recent_history=recent_history,
            thinking_level=router_cfg.thinking_level,
        )

    def _find_student_sub_agent(self, student: StudentProfile) -> BaseAgent:
        """Look up the registered student sub-agent matching ``student``."""
        expected_name = self.student_agent_names.get(student.id) or _student_agent_name(student)
        for agent in self.sub_agents:
            if agent.name == expected_name:
                return agent
        raise RuntimeError(f"Registered student sub-agent '{expected_name}' not found for student '{student.id}'")

    def _build_routing_event(self, invocation_id: str, decision: RoutingDecision) -> Event:
        """Emit routing telemetry via invocation ``temp:*`` state and JSON-safe metadata."""
        return Event(
            invocation_id=invocation_id,
            author=self.name,
            actions=EventActions(
                state_delta={
                    TurnStateKey.SELECTED_STUDENT_ID: decision.selected_student.id,
                    TurnStateKey.ROUTER_MS: decision.router_ms,
                    TurnStateKey.USED_FAST_PATH: decision.used_fast_path,
                }
            ),
            custom_metadata={
                ROUTING_METADATA_KEY: {
                    "selected_student_id": decision.selected_student.id,
                    "router_ms": decision.router_ms,
                    "used_fast_path": decision.used_fast_path,
                }
            },
        )

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event]:
        """Route the turn using invocation state and delegate to the chosen student sub-agent."""
        teacher_text = _extract_latest_user_text(ctx)
        raw_target = ctx.session.state.get(TurnStateKey.TARGET_AGENT_ID)
        target_agent_id = str(raw_target) if raw_target else None
        recent_history = extract_recent_history(ctx.session.events)
        decision = await self._select_student(
            teacher_text,
            target_agent_id=target_agent_id,
            recent_history=recent_history,
        )
        yield self._build_routing_event(ctx.invocation_id, decision)

        student_agent = self._find_student_sub_agent(decision.selected_student)
        async for event in student_agent.run_async(ctx):
            yield event


def build_classroom_turn_agent(
    *,
    snapshot: ScenarioTurnSnapshot,
    genai_client: genai.Client,
    model_factory: GeminiModelFactory = _default_model_factory,
    name: str = "classroom_turn_agent",
) -> ClassroomTurnAgent:
    """Build a stateless ``ClassroomTurnAgent`` with every scenario student registered as a sub-agent."""
    student_agent_names = _build_student_agent_names(snapshot.students)
    student_agents: list[BaseAgent] = [
        build_student_agent(
            student,
            agent_name=student_agent_names[student.id],
            snapshot=snapshot,
            genai_client=genai_client,
            model_factory=model_factory,
        )
        for student in snapshot.students
    ]
    return ClassroomTurnAgent(
        name=name,
        snapshot=snapshot,
        genai_client=genai_client,
        student_agent_names=student_agent_names,
        sub_agents=student_agents,
    )
