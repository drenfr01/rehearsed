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


_AI_STUDIO_ONLY_LIVE_MODELS: frozenset[str] = frozenset({"gemini-live-1"})
_DEFAULT_AI_STUDIO_LIVE_API_VERSION = "v1alpha"


def resolve_live_backend(
    model_name: str | None = None,
    *,
    override: GeminiLiveBackend | str | None = None,
) -> GeminiLiveBackend:
    """Resolve which API backend serves ``model_name`` (Vertex AI preferred)."""
    if override is not None:
        return GeminiLiveBackend(override.lower()) if isinstance(override, str) else override
    normalized = (model_name or settings.GEMINI_LIVE_MODEL).strip().lower()
    if normalized in _AI_STUDIO_ONLY_LIVE_MODELS:
        return GeminiLiveBackend.AI_STUDIO
    return settings.GEMINI_LIVE_BACKEND


def _resolve_live_api_version(backend: GeminiLiveBackend, api_version: str | None) -> str:
    """Resolve the Live API version, defaulting AI Studio to ``v1alpha`` like ADK."""
    if api_version is not None:
        return api_version
    if settings.GEMINI_LIVE_API_VERSION:
        return settings.GEMINI_LIVE_API_VERSION
    return _DEFAULT_AI_STUDIO_LIVE_API_VERSION if backend == GeminiLiveBackend.AI_STUDIO else ""


def build_live_client(
    *,
    backend: GeminiLiveBackend | str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    project: str | None = None,
    location: str | None = None,
    api_version: str | None = None,
) -> genai.Client:
    """Construct a ``genai.Client`` for Gemini Live isolated from Classroom's env vars."""
    resolved_backend = resolve_live_backend(model, override=backend)
    resolved_version = _resolve_live_api_version(resolved_backend, api_version)
    http_options = types.HttpOptions(api_version=resolved_version) if resolved_version else None

    if resolved_backend == GeminiLiveBackend.VERTEXAI:
        return genai.Client(
            vertexai=True,
            project=project if project is not None else settings.GOOGLE_CLOUD_PROJECT,
            location=location if location is not None else settings.GEMINI_LIVE_LOCATION,
            http_options=http_options,
        )

    resolved_api_key = api_key if api_key is not None else settings.GEMINI_LIVE_API_KEY
    if not resolved_api_key:
        target = model or settings.GEMINI_LIVE_MODEL
        raise ValueError(f"GEMINI_LIVE_API_KEY is required for AI Studio Live model '{target}'.")
    return genai.Client(
        vertexai=False,
        api_key=resolved_api_key,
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
        backend: GeminiLiveBackend | str | None = None,
    ) -> "ConfiguredGemini":
        """Create a ``ConfiguredGemini`` instance configured for a Gemini Live session."""
        resolved_model = model if model is not None else settings.GEMINI_LIVE_MODEL
        resolved_client = client if client is not None else build_live_client(backend=backend, model=resolved_model)
        return cls(model=resolved_model, client=resolved_client)
