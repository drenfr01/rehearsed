"""Gemini Live API WebSocket endpoint for one-on-one voice conversations.

This module provides a WebSocket endpoint that proxies audio between
the frontend client and the Gemini Live API, enabling real-time
voice conversations with AI agents.
"""

import asyncio
import base64
import json

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from google import genai
from langfuse import get_client, observe, propagate_attributes
from pydantic import BaseModel, Field

from app.api.v1.deps import (
    assert_scenario_access,
    can_access_owned_resource,
    can_access_scenario,
    get_current_session,
    get_database_service,
    get_genai_client,
)
from app.core.config import Environment, settings
from app.core.logging import logger
from app.schemas.feedback import SummaryFeedbackResponse
from app.services.database.base import DatabaseService
from app.services.gemini_live import (
    GeminiLiveSession,
    build_one_on_one_system_prompt,
)
from app.services.summary_feedback import generate_summary_feedback, load_summary_feedback_inputs
from app.utils.auth import verify_token
from app.utils.sanitization import sanitize_string

router = APIRouter()


class TranscriptMessage(BaseModel):
    """Message model for Gemini Live conversation transcript."""

    role: str = Field(..., description="'user' or 'agent'")
    text: str


class SummaryFeedbackRequest(BaseModel):
    """Request model for summary feedback endpoint."""

    scenario_id: int
    transcript: list[TranscriptMessage]


class SummaryFeedbackApiResponse(BaseModel):
    """Response model for summary feedback endpoint."""

    summary_feedback: SummaryFeedbackResponse | str


@router.post("/summary-feedback", response_model=SummaryFeedbackApiResponse)
async def get_summary_feedback(
    request: SummaryFeedbackRequest,
    session=Depends(get_current_session),
    db: DatabaseService = Depends(get_database_service),
    genai_client: genai.Client | None = Depends(get_genai_client),
):
    """Generate summary feedback for a Gemini Live conversation transcript."""
    async with db.unit_of_work() as uow:
        scenario = await uow.scenarios.get_scenario(request.scenario_id)
        assert_scenario_access(scenario, session.user_id)
        feedback_config, model_name, thinking_level = await load_summary_feedback_inputs(uow, request.scenario_id)

    conversation = [msg.model_dump() for msg in request.transcript]
    result = await generate_summary_feedback(
        feedback_config,
        conversation,
        model_name=model_name,
        thinking_level=thinking_level,
        client=genai_client,
    )

    return SummaryFeedbackApiResponse(summary_feedback=result)


def _is_allowed_ws_origin(websocket: WebSocket) -> bool:
    """Validate the WebSocket Origin header against ALLOWED_ORIGINS."""
    origin = websocket.headers.get("origin")
    if not origin:
        return settings.ENVIRONMENT == Environment.TEST
    return origin in settings.ALLOWED_ORIGINS


async def _authenticate_websocket(websocket: WebSocket, db: DatabaseService) -> tuple[str, int] | None:
    """Validate session token from WebSocket query params.

    Returns (session_id, user_id) on success, or None on failure.
    """
    token = websocket.query_params.get("token")
    if not token:
        await websocket.close(code=4001, reason="Missing token")
        return None

    try:
        token = sanitize_string(token)
        session_id = verify_token(token, expected_type="session")
        if session_id is None:
            await websocket.close(code=4001, reason="Invalid token")
            return None

        session_id = sanitize_string(session_id)
        async with db.unit_of_work() as uow:
            session = await uow.sessions.get_session(session_id)
        if session is None:
            await websocket.close(code=4001, reason="Session not found")
            return None

        return session.id, session.user_id
    except Exception as e:
        logger.error("ws_auth_failed", error=str(e))
        await websocket.close(code=4001, reason="Authentication failed")
        return None


@observe(name="gemini_live_session", capture_input=False)
async def _handle_gemini_session(
    websocket: WebSocket,
    session_id: str,
    user_id: int,
    db: DatabaseService,
):
    """Run the Gemini Live session loop with Langfuse tracing.

    The @observe decorator creates a top-level Langfuse trace, matching the
    pattern used in the chatbot's get_response flow.
    """
    langfuse = get_client()
    gemini_session: GeminiLiveSession | None = None
    receive_task: asyncio.Task | None = None

    with propagate_attributes(
        session_id=session_id,
        user_id=str(user_id),
        tags=["gemini-live"],
    ):
        try:
            while True:
                raw = await websocket.receive_text()
                msg = json.loads(raw)
                msg_type = msg.get("type")

                if msg_type == "setup":
                    scenario_id = msg.get("scenario_id")
                    agent_id = msg.get("agent_id")

                    if not scenario_id or not agent_id:
                        await websocket.send_json({"type": "error", "message": "scenario_id and agent_id required"})
                        continue

                    async with db.unit_of_work() as uow:
                        scenario = await uow.scenarios.get_scenario(scenario_id)
                        agent = await uow.agents.get_agent(agent_id)

                    if not scenario or not agent:
                        await websocket.send_json({"type": "error", "message": "Scenario or agent not found"})
                        continue

                    if not can_access_scenario(scenario, user_id):
                        await websocket.send_json({"type": "error", "message": "Access denied to this scenario"})
                        continue

                    if agent.scenario_id != scenario.id or not can_access_owned_resource(agent.owner_id, user_id):
                        await websocket.send_json({"type": "error", "message": "Access denied to this agent"})
                        continue

                    langfuse.update_current_span(
                        metadata={
                            "scenario_id": scenario_id,
                            "scenario_name": scenario.name,
                            "agent_id": agent_id,
                            "agent_name": agent.name,
                            "model": settings.GEMINI_LIVE_MODEL,
                        }
                    )

                    personality_desc = ""
                    if agent.agent_personality:
                        personality_desc = agent.agent_personality.personality_description

                    voice_name = "Aoede"
                    if agent.voice and agent.voice.voice_name:
                        voice_name = agent.voice.voice_name

                    system_prompt = build_one_on_one_system_prompt(
                        scenario_name=scenario.name,
                        scenario_overview=scenario.overview,
                        scenario_instructions=scenario.system_instructions,
                        agent_name=agent.name,
                        agent_personality=personality_desc,
                        agent_objective=agent.objective,
                        agent_instructions=agent.instructions,
                        agent_constraints=agent.constraints,
                        agent_context=agent.context,
                    )

                    gemini_session = GeminiLiveSession(
                        session_id=session_id,
                        system_instruction=system_prompt,
                        voice_name=voice_name,
                    )
                    await gemini_session.connect()

                    async def _relay_from_gemini(_session=gemini_session):
                        """Forward Gemini responses to the WebSocket client.

                        Accumulates transcript fragments per turn and logs a Langfuse
                        generation when turn_complete fires. The asyncio task inherits
                        the current OTel context so generations are nested under the
                        trace automatically.

                        Note: _session is captured via default arg to avoid closure
                        over a mutable outer variable.
                        """
                        _langfuse = get_client()
                        turn_user_parts: list[str] = []
                        turn_agent_parts: list[str] = []

                        try:
                            async for gemini_msg in _session.receive_messages():
                                msg_type = gemini_msg.get("type")

                                if msg_type == "transcript_user":
                                    turn_user_parts.append(gemini_msg["text"])
                                elif msg_type == "transcript_agent":
                                    turn_agent_parts.append(gemini_msg["text"])
                                elif msg_type == "turn_complete":
                                    user_text = " ".join(turn_user_parts).strip()
                                    agent_text = " ".join(turn_agent_parts).strip()
                                    if user_text or agent_text:
                                        with _langfuse.start_as_current_observation(
                                            as_type="generation",
                                            name="voice_turn",
                                            model=settings.GEMINI_LIVE_MODEL,
                                        ) as gen:
                                            gen.update(
                                                input=user_text or None,
                                                output=agent_text or None,
                                            )
                                    turn_user_parts = []
                                    turn_agent_parts = []

                                try:
                                    await websocket.send_json(gemini_msg)
                                except Exception:
                                    break
                        except Exception as e:
                            logger.warning("gemini_relay_error", error=str(e))

                    receive_task = asyncio.create_task(_relay_from_gemini())

                    initial_prompt = (scenario.initial_prompt or "").strip()
                    if not initial_prompt:
                        initial_prompt = "Hi, I'm the teacher. Please introduce yourself briefly."

                    await websocket.send_json(
                        {
                            "type": "setup_complete",
                            "initial_prompt": initial_prompt,
                        }
                    )

                    await gemini_session.send_text(initial_prompt)

                elif msg_type == "audio":
                    if gemini_session:
                        audio_bytes = base64.b64decode(msg["data"])
                        await gemini_session.send_audio(audio_bytes)

                elif msg_type == "text":
                    if gemini_session:
                        await gemini_session.send_text(msg["content"])

                elif msg_type == "end":
                    break

        except WebSocketDisconnect:
            logger.info("gemini_live_ws_disconnected", session_id=session_id)
        except json.JSONDecodeError:
            logger.warning("gemini_live_ws_invalid_json", session_id=session_id)
            try:
                await websocket.close(code=1003, reason="Invalid JSON")
            except Exception as close_err:
                logger.debug("gemini_live_ws_close_failed", session_id=session_id, error=str(close_err))
        except Exception as e:
            logger.error("gemini_live_ws_error", session_id=session_id, error=str(e))
            try:
                await websocket.send_json({"type": "error", "message": str(e)})
            except Exception as send_err:
                logger.debug("gemini_live_ws_error_send_failed", session_id=session_id, error=str(send_err))
        finally:
            if receive_task and not receive_task.done():
                receive_task.cancel()
                try:
                    await receive_task
                except asyncio.CancelledError:
                    logger.debug("gemini_live_receive_task_cancelled", session_id=session_id)
                except Exception as cancel_err:
                    logger.debug("gemini_live_receive_task_error", session_id=session_id, error=str(cancel_err))
            if gemini_session:
                await gemini_session.close()


@router.websocket("/ws")
async def gemini_live_ws(
    websocket: WebSocket,
    db: DatabaseService = Depends(get_database_service),
):
    """WebSocket endpoint for Gemini Live one-on-one conversations.

    Protocol:
      Client -> Server:
        { "type": "setup", "scenario_id": int, "agent_id": str }
        { "type": "audio", "data": "<base64 PCM 16-bit 16kHz>" }
        { "type": "text", "content": "..." }
        { "type": "end" }

      Server -> Client:
        { "type": "setup_complete" }
        { "type": "audio", "data": "<base64 PCM 16-bit 24kHz>" }
        { "type": "transcript_user", "text": "..." }
        { "type": "transcript_agent", "text": "..." }
        { "type": "turn_complete" }
        { "type": "error", "message": "..." }
    """
    if not _is_allowed_ws_origin(websocket):
        logger.warning("ws_origin_rejected", origin=websocket.headers.get("origin"))
        await websocket.close(code=4003, reason="Origin not allowed")
        return

    await websocket.accept()

    auth = await _authenticate_websocket(websocket, db)
    if auth is None:
        return
    session_id, user_id = auth

    logger.info("gemini_live_ws_connected", session_id=session_id)

    await _handle_gemini_session(websocket, session_id, user_id, db)

    get_client().flush()
