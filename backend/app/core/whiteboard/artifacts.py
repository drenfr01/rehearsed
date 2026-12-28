"""ADK BaseArtifactService helpers for canonical whiteboard snapshot storage."""

import re

from google.adk.artifacts import BaseArtifactService
from google.genai import types

from app.core.logging import logger

ADK_WHITEBOARD_APP_NAME = "rehearsed_classroom"
_SAFE_TURN_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_MIME_TO_EXT: dict[str, str] = {
    "image/webp": "webp",
    "image/jpeg": "jpg",
    "image/png": "png",
}
_EXT_TO_MIME: dict[str, str] = {
    ".webp": "image/webp",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}


def canonical_artifact_filename(turn_id: str, mime_type: str = "image/webp") -> str:
    """Return a safe, canonical artifact filename for a turn snapshot."""
    safe_turn = _SAFE_TURN_RE.sub("_", turn_id.strip()).strip("_") or "turn"
    ext = _MIME_TO_EXT.get(mime_type.lower(), "webp")
    return f"turn_{safe_turn}.{ext}"


def mime_type_for_filename(filename: str) -> str:
    """Infer MIME type from a canonical whiteboard artifact filename."""
    lower = filename.lower()
    for ext, mime in _EXT_TO_MIME.items():
        if lower.endswith(ext):
            return mime
    return "application/octet-stream"


async def save_whiteboard_snapshot(
    artifact_service: BaseArtifactService,
    *,
    user_id: int,
    run_id: str,
    turn_id: str,
    image_bytes: bytes,
    mime_type: str = "image/webp",
) -> str | None:
    """Persist a snapshot via ADK's artifact service, returning filename or ``None`` on error."""
    filename = canonical_artifact_filename(turn_id, mime_type)
    try:
        await artifact_service.save_artifact(
            app_name=ADK_WHITEBOARD_APP_NAME,
            user_id=str(user_id),
            session_id=run_id,
            filename=filename,
            artifact=types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
        )
        return filename
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "whiteboard_artifact_upload_failed",
            run_id=run_id,
            turn_id=turn_id,
            filename=filename,
            error_type=type(exc).__name__,
            error=str(exc),
        )
        return None


async def load_whiteboard_snapshot(
    artifact_service: BaseArtifactService,
    *,
    user_id: int,
    run_id: str,
    filename: str,
) -> tuple[bytes, str] | None:
    """Load a previously saved snapshot part as ``(bytes, mime_type)``, or ``None`` if missing."""
    try:
        part = await artifact_service.load_artifact(
            app_name=ADK_WHITEBOARD_APP_NAME,
            user_id=str(user_id),
            session_id=run_id,
            filename=filename,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "whiteboard_artifact_load_failed",
            run_id=run_id,
            filename=filename,
            error_type=type(exc).__name__,
            error=str(exc),
        )
        return None

    if part is None or part.inline_data is None or not part.inline_data.data:
        return None
    mime_type = part.inline_data.mime_type or mime_type_for_filename(filename)
    return bytes(part.inline_data.data), mime_type
