"""Legacy SpeechToTextService shim delegating to async Gemini audio ingress."""

from google import genai
from google.genai.errors import APIError

from app.core.adk.voice_ingress import transcribe_audio_only
from app.core.logging import logger


class SpeechToTextService:
    """Thin compatibility shim over Gemini audio ingress (removed with ``/chatbot/*`` in PR 6f)."""

    def __init__(self, client: genai.Client | None = None) -> None:
        """Initialize the shim with an optional injected ``genai.Client``."""
        self._client = client

    async def transcribe_audio(self, audio_content: bytes, *, mime_type: str = "audio/webm") -> str | None:
        """Transcribe audio content via async Gemini multimodal generation."""
        try:
            return await transcribe_audio_only(audio_content, mime_type=mime_type, client=self._client)
        except (APIError, ValueError, RuntimeError) as exc:
            logger.error("audio_transcription_failed", error_type=type(exc).__name__, error=str(exc))
            return None
