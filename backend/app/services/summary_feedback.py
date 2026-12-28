"""Shared summary feedback generation service.

Used by both the langgraph classroom flow and one-on-one Gemini Live sessions.
"""

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from app.core.config import settings
from app.core.llm import create_chat_llm
from app.core.logging import logger
from app.core.prompts.feedback import format_feedback_instructions
from app.schemas.graph import SummaryFeedbackResponse
from app.services.database import UnitOfWork, database_service


async def _load_summary_feedback_config(scenario_id: int, uow: UnitOfWork | None):
    """Fetch summary feedback configuration using ``uow`` or a short-lived UnitOfWork."""
    if uow is not None:
        return await uow.feedback.get_feedback_by_type("summary", scenario_id)
    async with database_service.unit_of_work() as db_uow:
        return await db_uow.feedback.get_feedback_by_type("summary", scenario_id)


async def _resolve_summary_model(uow: UnitOfWork | None) -> str:
    """Resolve the configured model name for summary feedback with fallback."""
    try:
        if uow is not None:
            resolved = await uow.agent_llm_config.get_model_name_for_agent("summary_feedback")
        else:
            async with database_service.unit_of_work() as db_uow:
                resolved = await db_uow.agent_llm_config.get_model_name_for_agent("summary_feedback")
        if resolved:
            return resolved
    except Exception as e:
        logger.warning("summary_feedback_model_resolution_failed", error=str(e))
    return settings.LLM_MODEL


async def generate_summary_feedback(
    scenario_id: int,
    conversation_messages: list[dict],
    llm=None,
    *,
    uow: UnitOfWork | None = None,
) -> SummaryFeedbackResponse | str:
    """Generate summary feedback for a conversation.

    Args:
        scenario_id: The scenario ID to look up feedback configuration.
        conversation_messages: List of dicts with "role" ('user' | 'agent')
            and "text" keys representing the conversation transcript.
        llm: Optional pre-configured LLM instance. If not provided, a default
            is created using DB-configured model selection.
        uow: Optional request-scoped UnitOfWork. When omitted, a short-lived
            UnitOfWork is opened and closed automatically.

    Returns:
        A SummaryFeedbackResponse on success, or a fallback string on failure.
    """
    feedback = await _load_summary_feedback_config(scenario_id, uow)

    if feedback is None:
        logger.warning("summary_feedback_not_found", scenario_id=scenario_id)
        return "No summary feedback configured for this scenario."

    system_instructions = format_feedback_instructions(
        objective=feedback.objective,
        instructions=feedback.instructions,
        constraints=feedback.constraints,
        context=feedback.context,
        output_format=feedback.output_format,
    )

    langchain_messages = [SystemMessage(content=system_instructions)]
    for msg in conversation_messages:
        text = msg.get("text", "")
        if not text:
            continue
        if msg.get("role") == "user":
            langchain_messages.append(HumanMessage(content=text))
        else:
            langchain_messages.append(AIMessage(content=text))

    if llm is None:
        llm = create_chat_llm(await _resolve_summary_model(uow))

    response = await llm.with_structured_output(
        SummaryFeedbackResponse, method="json_schema", include_raw=True
    ).ainvoke(langchain_messages)

    if response["parsed"] is None:
        logger.error(
            "summary_feedback_generation_failed",
            error=response["raw"],
            exc_info=True,
        )
        return "Could not generate summary feedback"

    return response["parsed"]
