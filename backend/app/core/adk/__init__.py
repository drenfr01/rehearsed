"""Google ADK classroom orchestration package."""

from app.core.adk.classroom_agent import (
    ROUTING_METADATA_KEY,
    ClassroomTurnAgent,
    TurnMetadataPlugin,
    TurnStateKey,
    build_classroom_turn_agent,
    build_student_agent,
    extract_non_thought_text,
    extract_recent_history,
)
from app.core.adk.inline_feedback import (
    InlineFeedbackPayload,
    InlineFeedbackRequest,
    generate_and_persist_inline_feedback,
)
from app.core.adk.models import (
    ConfiguredGemini,
    build_thinking_config,
    build_vertex_client,
    parse_structured_json,
    strip_markdown_json_fence,
)
from app.core.adk.orchestrator import ADK_APP_NAME, ADKClassroomOrchestrator, ADKOrchestratorDeps
from app.core.adk.prompts import (
    build_inline_feedback_prompt,
    build_student_system_instruction,
    format_conversation_history,
    strip_historical_images_callback,
)
from app.core.adk.routing import (
    build_router_prompt,
    fast_path_select_student,
    format_routing_context,
    route_student_with_llm,
    summarize_line,
)
from app.core.adk.session_service import create_adk_session_service
from app.core.adk.snapshot import load_turn_snapshot
from app.core.adk.telemetry import adk_trace_context, setup_adk_telemetry
from app.core.adk.types import (
    DEFAULT_THINKING_LEVELS,
    AgentRuntimeConfig,
    HistorySummary,
    InlineFeedbackConfig,
    InlineFeedbackEntry,
    RoutingDecision,
    ScenarioTurnSnapshot,
    SessionMessageEntry,
    SessionSnapshot,
    StudentProfile,
    resolve_agent_config,
)

__all__ = [
    "ADK_APP_NAME",
    "ADKClassroomOrchestrator",
    "ADKOrchestratorDeps",
    "DEFAULT_THINKING_LEVELS",
    "ROUTING_METADATA_KEY",
    "AgentRuntimeConfig",
    "ClassroomTurnAgent",
    "ConfiguredGemini",
    "HistorySummary",
    "InlineFeedbackConfig",
    "InlineFeedbackEntry",
    "InlineFeedbackPayload",
    "InlineFeedbackRequest",
    "RoutingDecision",
    "ScenarioTurnSnapshot",
    "SessionMessageEntry",
    "SessionSnapshot",
    "StudentProfile",
    "TurnMetadataPlugin",
    "TurnStateKey",
    "adk_trace_context",
    "build_classroom_turn_agent",
    "build_inline_feedback_prompt",
    "build_router_prompt",
    "build_student_agent",
    "build_student_system_instruction",
    "build_thinking_config",
    "build_vertex_client",
    "create_adk_session_service",
    "extract_non_thought_text",
    "extract_recent_history",
    "fast_path_select_student",
    "format_conversation_history",
    "format_routing_context",
    "generate_and_persist_inline_feedback",
    "load_turn_snapshot",
    "parse_structured_json",
    "resolve_agent_config",
    "route_student_with_llm",
    "setup_adk_telemetry",
    "strip_historical_images_callback",
    "strip_markdown_json_fence",
    "summarize_line",
]
