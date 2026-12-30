"""Vertex AI Gemini 3.8 TTS Voice Design service for custom persistent voice personas."""

import io
import wave
from dataclasses import dataclass
from typing import Any, cast

from google import genai

from app.core.adk.models import build_vertex_client
from app.core.config import settings
from app.models.agent import VoicePitch

_CUSTOM_VOICE_PREFIXES = ("voice_", "voicekey_")
_PCM_SAMPLE_RATE_HZ = 24000
_PCM_CHANNELS = 1
_PCM_SAMPLE_WIDTH_BYTES = 2


@dataclass(frozen=True, slots=True)
class VoiceDesignSpec:
    """Parameters for designing or remixing a persistent prompted voice persona."""

    display_name: str
    prompt: str
    base_voice: str | None = None
    gender: str | None = None
    pitch: VoicePitch | str | None = None
    accent: str | None = None
    language_code: str | None = None
    model_name: str | None = None


@dataclass(frozen=True, slots=True)
class DesignedVoiceResult:
    """Provider output from creating a persistent custom voice persona."""

    voice_id: str
    sample_audio_base64: str | None = None
    sample_audio_mime_type: str | None = None


def is_custom_voice_id(voice_name: str) -> bool:
    """Return True when ``voice_name`` is a stored Voice ID or replication key."""
    return voice_name.strip().startswith(_CUSTOM_VOICE_PREFIXES)


def ensure_wav_bytes(audio_bytes: bytes, *, sample_rate: int = _PCM_SAMPLE_RATE_HZ) -> bytes:
    """Return ``audio_bytes`` as a playable WAV container, wrapping headerless 16-bit mono PCM."""
    if not audio_bytes or (len(audio_bytes) >= 12 and audio_bytes[:4] == b"RIFF" and audio_bytes[8:12] == b"WAVE"):
        return audio_bytes
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(_PCM_CHANNELS)
        wav_file.setsampwidth(_PCM_SAMPLE_WIDTH_BYTES)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(audio_bytes)
    return buffer.getvalue()


def _build_voice_create_payload(spec: VoiceDesignSpec) -> dict[str, Any]:
    """Assemble the Vertex AI ``voices.create`` payload for a prompted voice."""
    prompted: dict[str, str] = {"input": spec.prompt.strip()}
    if spec.base_voice and spec.base_voice.strip():
        prompted["base_voice"] = spec.base_voice.strip()

    payload: dict[str, Any] = {
        "type": "prompted",
        "display_name": spec.display_name.strip(),
        "model": spec.model_name or settings.TTS_VOICE_DESIGN_MODEL,
        "prompted": prompted,
    }
    optional_fields = {
        "gender": spec.gender.strip() if spec.gender else None,
        "pitch": str(spec.pitch).strip() if spec.pitch is not None else None,
        "accent": spec.accent.strip() if spec.accent else None,
        "language_code": spec.language_code.strip() if spec.language_code else None,
    }
    for key, value in optional_fields.items():
        if value:
            payload[key] = value
    return payload


class GeminiVoiceDesignService:
    """Async wrapper around Vertex AI ``google.genai`` Voices API for prompted personas."""

    def __init__(self, genai_client: genai.Client | None = None) -> None:
        """Initialize the voice design service with an optional pre-warmed Vertex client."""
        self._genai_client: genai.Client | None = genai_client

    @property
    def client(self) -> genai.Client:
        """Return the shared Vertex ``genai.Client``, constructing it lazily if needed."""
        if self._genai_client is None:
            self._genai_client = build_vertex_client(location=settings.TTS_LOCATION)
        return self._genai_client

    async def create_prompted_voice(self, spec: VoiceDesignSpec) -> DesignedVoiceResult:
        """Create a persistent custom voice persona via ``client.aio.voices.create``."""
        payload = _build_voice_create_payload(spec)
        created = await self.client.aio.voices.create(store=True, voice=cast(Any, payload))
        voice_id = getattr(created, "id", None)
        if not isinstance(voice_id, str) or not voice_id.strip():
            raise RuntimeError("Vertex AI Voices API did not return a voice ID")

        sample_audio = getattr(created, "sample_audio", None)
        sample_data = getattr(sample_audio, "data", None)
        sample_mime = getattr(sample_audio, "mime_type", None)
        return DesignedVoiceResult(
            voice_id=voice_id.strip(),
            sample_audio_base64=str(sample_data) if sample_data else None,
            sample_audio_mime_type=str(sample_mime) if sample_mime else None,
        )

    async def delete_voice(self, voice_id: str) -> None:
        """Delete a stored custom voice persona from Vertex AI."""
        await self.client.aio.voices.delete(id=voice_id)
