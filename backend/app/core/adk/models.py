"""Gemini model and Vertex AI client builders for ADK agents."""

from google import genai
from google.adk.models.google_llm import Gemini
from google.genai import types

from app.core.config import GeminiLiveBackend, settings
from app.models.agent_llm_config import ThinkingLevel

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
        thinking_level=_THINKING_LEVEL_MAP.get(resolved, types.ThinkingLevel.LOW),
        include_thoughts=include_thoughts,
    )


def build_vertex_client(
    *,
    project: str | None = None,
    location: str | None = None,
) -> genai.Client:
    """Construct a ``google.genai.Client`` configured for Vertex AI."""
    return genai.Client(
        vertexai=True,
        project=project if project is not None else settings.GOOGLE_CLOUD_PROJECT,
        location=location if location is not None else settings.GOOGLE_CLOUD_LOCATION,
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
