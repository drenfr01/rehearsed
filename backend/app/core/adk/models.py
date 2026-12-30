"""Gemini model, Vertex AI client, and structured JSON helpers for ADK agents."""

import re

from google import genai
from google.adk.models.google_llm import Gemini
from google.genai import types
from pydantic import BaseModel

from app.core.config import GeminiLiveBackend, settings
from app.models.agent_llm_config import ThinkingLevel

_CODE_FENCE_START_RE = re.compile(r"^```(?:json)?\s*", re.IGNORECASE)
_CODE_FENCE_END_RE = re.compile(r"\s*```$")

_THINKING_LEVEL_MAP: dict[ThinkingLevel, types.ThinkingLevel] = {
    ThinkingLevel.MINIMAL: types.ThinkingLevel.MINIMAL,
    ThinkingLevel.LOW: types.ThinkingLevel.LOW,
    ThinkingLevel.MEDIUM: types.ThinkingLevel.MEDIUM,
    ThinkingLevel.HIGH: types.ThinkingLevel.HIGH,
    ThinkingLevel.XHIGH: types.ThinkingLevel.XHIGH,
}


def build_thinking_config(
    thinking_level: ThinkingLevel | str,
    *,
    include_thoughts: bool = False,
) -> types.ThinkingConfig:
    """Build a ``types.ThinkingConfig`` from a DB-configured ``ThinkingLevel``."""
    resolved = ThinkingLevel(thinking_level) if isinstance(thinking_level, str) else thinking_level
    return types.ThinkingConfig(
        thinking_level=_THINKING_LEVEL_MAP[resolved],
        include_thoughts=include_thoughts,
    )


def strip_markdown_json_fence(raw_text: str) -> str:
    """Remove optional surrounding markdown code fences (case-insensitive ``json`` tag)."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = _CODE_FENCE_START_RE.sub("", cleaned)
        cleaned = _CODE_FENCE_END_RE.sub("", cleaned)
    return cleaned.strip()


def parse_structured_json[T: BaseModel](raw_text: str | None, model_cls: type[T]) -> T:
    """Parse structured JSON model output, stripping optional markdown fences."""
    if not raw_text or not raw_text.strip():
        raise ValueError("Empty structured JSON response")
    cleaned = strip_markdown_json_fence(raw_text)
    return model_cls.model_validate_json(cleaned)


def build_vertex_client(
    *,
    project: str | None = None,
    location: str | None = None,
    timeout_ms: int | None = None,
    retry_attempts: int | None = None,
) -> genai.Client:
    """Construct a ``google.genai.Client`` configured for Vertex AI with timeout and retries."""
    resolved_timeout = timeout_ms if timeout_ms is not None else settings.LLM_HTTP_TIMEOUT_MS
    resolved_attempts = retry_attempts if retry_attempts is not None else settings.LLM_HTTP_RETRY_ATTEMPTS
    return genai.Client(
        vertexai=True,
        project=project if project is not None else settings.GOOGLE_CLOUD_PROJECT,
        location=location if location is not None else settings.GOOGLE_CLOUD_LOCATION,
        http_options=types.HttpOptions(
            timeout=resolved_timeout,
            retry_options=types.HttpRetryOptions(attempts=resolved_attempts),
        ),
    )


def build_live_client(
    *,
    backend: GeminiLiveBackend | str | None = None,
    api_key: str | None = None,
    project: str | None = None,
    location: str | None = None,
    api_version: str | None = None,
) -> genai.Client:
    """Construct a ``genai.Client`` for Gemini Live isolated from Classroom's env vars."""
    resolved_backend = (
        GeminiLiveBackend(backend.lower())
        if isinstance(backend, str)
        else (backend if backend is not None else settings.GEMINI_LIVE_BACKEND)
    )
    resolved_version = api_version if api_version is not None else settings.GEMINI_LIVE_API_VERSION
    http_options = types.HttpOptions(api_version=resolved_version) if resolved_version else None

    if resolved_backend == GeminiLiveBackend.VERTEXAI:
        return genai.Client(
            vertexai=True,
            project=project if project is not None else settings.GOOGLE_CLOUD_PROJECT,
            location=location if location is not None else settings.GEMINI_LIVE_LOCATION,
            http_options=http_options,
        )

    return genai.Client(
        vertexai=False,
        api_key=api_key if api_key is not None else settings.GEMINI_LIVE_API_KEY,
        http_options=http_options,
    )


class ConfiguredGemini(Gemini):
    """ADK Gemini model wrapper injecting an explicit Vertex, AI Studio, or test ``genai.Client``."""

    def __init__(
        self,
        *,
        model: str,
        client: genai.Client | None = None,
        retry_options: types.HttpRetryOptions | None = None,
    ) -> None:
        """Initialize the Gemini wrapper with optional pre-built client."""
        resolved_client = client if client is not None else build_vertex_client()
        super().__init__(
            model=model,
            client=resolved_client,
            retry_options=retry_options,
        )

    @classmethod
    def for_live(
        cls,
        *,
        model: str | None = None,
        client: genai.Client | None = None,
    ) -> "ConfiguredGemini":
        """Create a ``ConfiguredGemini`` instance configured for ``gemini-live-1`` sessions."""
        resolved_model = model if model is not None else settings.GEMINI_LIVE_MODEL
        resolved_client = client if client is not None else build_live_client()
        return cls(model=resolved_model, client=resolved_client)
