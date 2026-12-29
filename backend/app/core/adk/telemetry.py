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


@contextmanager
def adk_trace_context(
    *,
    run_id: str,
    research_subject_id: str,
    trace_name: str = "classroom_turn",
    metadata: dict[str, Any] | None = None,
) -> Generator[None]:
    """Attach IRB-safe opaque subject and run metadata to the active Langfuse/OTel span."""
    sanitized_meta = {str(k): str(v) for k, v in (metadata or {}).items()}
    with propagate_attributes(
        session_id=run_id,
        user_id=research_subject_id,
        metadata=sanitized_meta,
        trace_name=trace_name,
        environment=settings.ENVIRONMENT.value,
    ):
        yield
