"""Shared summary feedback generation service.

Used by both the langgraph classroom flow and one-on-one Gemini Live sessions.
Callers load database inputs in a short-lived UnitOfWork and close it before
calling ``generate_summary_feedback`` so no connection is held during LLM I/O.
"""

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.core.llm import create_chat_llm
from app.core.logging import logger
from app.core.prompts.feedback import format_feedback_instructions
from app.models.feedback import Feedback
from app.schemas.graph import SummaryFeedbackResponse
from app.services.database.uow import UnitOfWork


async def load_summary_feedback_inputs(uow: UnitOfWork, scenario_id: int) -> tuple[Feedback | None, str]:
    """Load summary feedback config and resolved model name within one UnitOfWork."""
    feedback = await uow.feedback.get_feedback_by_type("summary", scenario_id)
    try:
        resolved = await uow.agent_llm_config.get_model_name_for_agent("summary_feedback")
        model_name = resolved or settings.LLM_MODEL
    except SQLAlchemyError as err:
        logger.warning("summary_feedback_model_resolution_failed", error=str(err))
        model_name = settings.LLM_MODEL
    return feedback, model_name


async def generate_summary_feedback(
    feedback: Feedback | None,
    conversation_messages: list[dict],
    *,
    model_name: str | None = None,
    llm: BaseChatModel | None = None,
) -> SummaryFeedbackResponse | str:
    """Generate summary feedback purely from loaded config and conversation transcript."""
    if feedback is None:
        logger.warning("summary_feedback_not_found")
        return "No summary feedback configured for this scenario."

    system_instructions = format_feedback_instructions(
        objective=feedback.objective,
        instructions=feedback.instructions,
        constraints=feedback.constraints,
        context=feedback.context,
        output_format=feedback.output_format,
    )

    langchain_messages: list[BaseMessage] = [SystemMessage(content=system_instructions)]
    for msg in conversation_messages:
        text = msg.get("text", "")
        if not text:
            continue
        if msg.get("role") == "user":
            langchain_messages.append(HumanMessage(content=text))
        else:
            langchain_messages.append(AIMessage(content=text))

    target_llm = llm if llm is not None else create_chat_llm(model_name or settings.LLM_MODEL)
    response = await target_llm.with_structured_output(
        SummaryFeedbackResponse, method="json_schema", include_raw=True
    ).ainvoke(langchain_messages)

    if isinstance(response, dict) and response.get("parsed") is not None:
        return response["parsed"]

    raw = response.get("raw") if isinstance(response, dict) else response
    logger.error("summary_feedback_generation_failed", error=raw, exc_info=True)
    return "Could not generate summary feedback"
