"""Lean core protocols for orchestrator and text-to-speech boundaries."""

from collections.abc import AsyncIterator
from typing import Any, Protocol, runtime_checkable

from app.core.domain import TurnRequest, TurnStreamEvent


@runtime_checkable
class ClassroomOrchestrator(Protocol):
    """Boundary contract for turn-based classroom simulation orchestrators."""

    def stream_turn(self, request: TurnRequest) -> AsyncIterator[TurnStreamEvent]:
        """Execute a teacher turn and yield typed streaming events."""
        ...

    async def get_session_snapshot(self, run_id: str, user_id: int) -> dict[str, Any]:
        """Return the current conversation snapshot for ``run_id``."""
        ...

    async def clear_session(self, run_id: str, user_id: int) -> None:
        """Delete stored conversation history for ``run_id``."""
        ...


@runtime_checkable
class TextToSpeech(Protocol):
    """Boundary contract for buffered and streaming speech synthesis."""

    async def synthesize(self, *, prompt: str, text: str, voice_name: str) -> bytes:
        """Synthesize a complete text utterance into audio bytes."""
        ...

    def synthesize_stream(
        self,
        *,
        prompt: str,
        text_stream: AsyncIterator[str],
        voice_name: str,
    ) -> AsyncIterator[bytes]:
        """Stream synthesized audio bytes as text clauses arrive."""
        ...
