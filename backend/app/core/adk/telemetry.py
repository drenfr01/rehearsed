"""Unified OpenTelemetry -> Langfuse instrumentation helpers for Google ADK."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from langfuse import propagate_attributes

from app.core.config import Environment, settings
from app.core.logging import logger


class _TelemetryState:
    """Process-local idempotency guard for OpenInference ADK instrumentation."""

    def __init__(self) -> None:
        self.instrumented = False


_state = _TelemetryState()


def setup_adk_telemetry() -> bool:
    """Register OpenInference Google ADK instrumentation once when Langfuse keys are configured."""
    if _state.instrumented:
        return True
    if settings.ENVIRONMENT == Environment.TEST:
        return False
    if not (settings.LANGFUSE_PUBLIC_KEY and settings.LANGFUSE_SECRET_KEY):
        logger.info("adk_telemetry_skipped", reason="missing_langfuse_credentials")
        return False

    from openinference.instrumentation.google_adk import GoogleADKInstrumentor

    GoogleADKInstrumentor().instrument()
    _state.instrumented = True
    logger.info("adk_telemetry_initialized", environment=settings.ENVIRONMENT.value)
    return True


_FORBIDDEN_METADATA_KEYS = (
    "email",
    "password",
    "token",
    "secret",
    "authorization",
    "raw_user_id",
    "ssn",
)


def _validate_research_subject_id(subject_id: str) -> str:
    """Reject empty or email-like identifiers so Langfuse only receives opaque pseudonyms."""
    cleaned = subject_id.strip()
    if not cleaned or "@" in cleaned:
        raise ValueError("research_subject_id must be an opaque pseudonym without PII")
    return cleaned


def _sanitize_trace_metadata(metadata: dict[str, Any] | None) -> dict[str, str]:
    """Drop forbidden PII/secret keys and stringify values before emitting telemetry."""
    if not metadata:
        return {}
    sanitized: dict[str, str] = {}
    for key, value in metadata.items():
        key_str = str(key)
        lowered = key_str.lower()
        if any(forbidden in lowered for forbidden in _FORBIDDEN_METADATA_KEYS):
            continue
        sanitized[key_str] = str(value)
    return sanitized


@contextmanager
def adk_trace_context(
    *,
    run_id: str,
    research_subject_id: str,
    metadata: dict[str, Any] | None = None,
    trace_name: str = "classroom_turn",
) -> Generator[None]:
    """Attach IRB-safe opaque subject and run metadata to the active Langfuse/OTel span."""
    safe_subject_id = _validate_research_subject_id(research_subject_id)
    sanitized_meta = _sanitize_trace_metadata(metadata)
    with propagate_attributes(
        session_id=run_id,
        user_id=safe_subject_id,
        metadata=sanitized_meta,
        trace_name=trace_name,
        environment=settings.ENVIRONMENT.value,
    ):
        yield
