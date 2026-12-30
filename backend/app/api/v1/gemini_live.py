"""Thin WebSocket router for 1-on-1 Gemini Live voice sessions backed by ADK."""

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from google.adk.artifacts import BaseArtifactService
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1.deps import (
    get_artifact_service,
    get_database_service,
    get_live_orchestrator,
    resolve_auth_context_from_token,
)
from app.core.adk.live_orchestrator import ADKLiveOrchestrator
from app.core.config import Environment, settings
from app.core.logging import logger
from app.services.database.base import DatabaseService
from app.services.live_session import (
    WS_CLOSE_AUTH,
    WS_CLOSE_ORIGIN,
    WS_CLOSE_TOO_LARGE,
    LiveSessionBridge,
    LiveSessionDeps,
    acquire_live_lease,
    resolve_live_spec,
    safe_close_ws,
)

router = APIRouter()


def _is_allowed_ws_origin(websocket: WebSocket) -> bool:
    """Validate the WebSocket Origin header against ``ALLOWED_ORIGINS``."""
    origin = websocket.headers.get("origin")
    if not origin:
        return settings.ENVIRONMENT == Environment.TEST
    return origin in settings.ALLOWED_ORIGINS


async def _parse_setup_json(websocket: WebSocket, text_data: str) -> dict[str, Any] | None:
    """Parse and validate that the initial frame is a JSON object with ``type='setup'``."""
    try:
        payload = json.loads(text_data)
    except json.JSONDecodeError:
        await safe_close_ws(websocket, WS_CLOSE_AUTH, "Invalid setup JSON")
        return None
    if not isinstance(payload, dict) or payload.get("type") != "setup":
        await safe_close_ws(websocket, WS_CLOSE_AUTH, "First frame must be setup")
        return None
    return payload


async def _receive_setup_frame(websocket: WebSocket) -> dict[str, Any] | None:
    """Wait for a bounded, valid JSON ``setup`` frame within the pre-auth timeout."""
    try:
        frame = await asyncio.wait_for(
            websocket.receive(),
            timeout=settings.GEMINI_LIVE_PRE_AUTH_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        await safe_close_ws(websocket, WS_CLOSE_AUTH, "Setup timeout")
        return None
    except WebSocketDisconnect:
        return None

    if frame.get("type") == "websocket.disconnect":
        return None
    text_data = frame.get("text")
    if not isinstance(text_data, str):
        await safe_close_ws(websocket, WS_CLOSE_AUTH, "Expected setup JSON frame")
        return None
    if len(text_data.encode("utf-8")) > settings.GEMINI_LIVE_MAX_WS_FRAME_BYTES:
        await safe_close_ws(websocket, WS_CLOSE_TOO_LARGE, "Frame too large")
        return None
    return await _parse_setup_json(websocket, text_data)


async def _authenticate_setup_token(
    websocket: WebSocket,
    raw_token: Any,
    db: DatabaseService,
) -> int | None:
    """Verify the JWT supplied inside the ``setup`` frame and return its approved ``user_id``."""
    if not isinstance(raw_token, str) or not raw_token.strip():
        await safe_close_ws(websocket, WS_CLOSE_AUTH, "Missing token")
        return None
    try:
        auth_context = await resolve_auth_context_from_token(db, raw_token)
        if auth_context is None or not auth_context.user.is_approved or auth_context.user.id is None:
            await safe_close_ws(websocket, WS_CLOSE_AUTH, "Invalid token or unapproved session")
            return None
        return auth_context.user.id
    except (SQLAlchemyError, ValueError) as exc:
        logger.error("ws_auth_failed", error=str(exc))
        await safe_close_ws(websocket, WS_CLOSE_AUTH, "Authentication failed")
        return None


@router.websocket("/ws")
async def gemini_live_ws(
    websocket: WebSocket,
    db: DatabaseService = Depends(get_database_service),
    live_orchestrator: ADKLiveOrchestrator = Depends(get_live_orchestrator),
    artifact_service: BaseArtifactService = Depends(get_artifact_service),
) -> None:
    """WebSocket endpoint for 1-on-1 Gemini Live voice sessions via ADK ``Runner.run_live``.

    Protocol:
      Client -> Server:
        JSON setup frame (within 5s):
          { "type": "setup", "token": "<jwt>", "scenario_id": int, "agent_id": str, "run_id"?: str }
        Binary frames: raw PCM 16-bit 16kHz uplink audio (20-40ms chunks)
        JSON control frames:
          { "type": "text", "content": "..." }
          { "type": "whiteboard_update", "base_version": int, "board_diff": [...], ... }
          { "type": "end" }

      Server -> Client:
        Binary frames: raw PCM 16-bit 24kHz downlink audio
        JSON frames:
          { "type": "setup_complete", "run_id": str, "initial_prompt"?: str, "whiteboard_enabled": bool }
          { "type": "transcript_user", "text": str, "is_final": bool }
          { "type": "transcript_agent", "text": str, "is_final": bool }
          { "type": "whiteboard_update", ... }
          { "type": "whiteboard_conflict", ... }
          { "type": "interrupted" }
          { "type": "turn_complete" }
          { "type": "resumption_update", "resumable": bool }
          { "type": "session_ended", "reason": "idle_timeout" | "max_duration" }
          { "type": "error", "message": str, "code"?: str }
    """
    if not _is_allowed_ws_origin(websocket):
        logger.warning("ws_origin_rejected", origin=websocket.headers.get("origin"))
        await safe_close_ws(websocket, WS_CLOSE_ORIGIN, "Origin not allowed")
        return

    await websocket.accept()
    setup_msg = await _receive_setup_frame(websocket)
    if setup_msg is None:
        return
    user_id = await _authenticate_setup_token(websocket, setup_msg.get("token"), db)
    if user_id is None:
        return
    spec, spec_err = await resolve_live_spec(db, user_id, setup_msg)
    if spec is None:
        await websocket.send_json({"type": "error", "message": spec_err or "Invalid setup"})
        await safe_close_ws(websocket, WS_CLOSE_AUTH, spec_err or "Invalid setup")
        return
    connection_id = await acquire_live_lease(websocket, db, user_id, spec.run_id)
    if connection_id is None:
        return

    logger.info("gemini_live_ws_connected", run_id=spec.run_id, user_id=user_id)
    bridge = LiveSessionBridge(
        websocket=websocket,
        deps=LiveSessionDeps(
            db=db,
            live_orchestrator=live_orchestrator,
            artifact_service=artifact_service,
            spec=spec,
            connection_id=connection_id,
        ),
    )
    await bridge.run()
