"""Text-to-speech service using Vertex AI ``google.genai`` with clause-pipelined streaming."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from google import genai
from google.genai import types

from app.core.adk.models import build_vertex_client
from app.core.config import settings
from app.services.voice_design import is_custom_voice_id

PCM_SAMPLE_RATE_HZ = 24000
DEFAULT_MAX_CONCURRENT_CLAUSES = 2
_DEFAULT_MIN_CLAUSE_CHARS = 48
_CLAUSE_PUNCTUATION = frozenset({".", "!", "?", ";", ":", "\n"})

type _ClauseItem = bytes | Exception | None
type _ClauseQueue = asyncio.Queue[_ClauseItem]


@dataclass(frozen=True, slots=True)
class _ClauseStreamSpec:
    """Immutable per-turn parameters shared across pipelined clause synthesis tasks."""

    model_name: str
    prompt: str
    config: types.GenerateContentConfig


def _find_clause_split(buffer: str, min_chars: int) -> int | None:
    """Return a safe cut index inside ``buffer`` on punctuation or word boundary."""
    for idx, ch in enumerate(buffer):
        if ch in _CLAUSE_PUNCTUATION and (idx + 1 < len(buffer) and buffer[idx + 1].isspace() or ch == "\n"):
            return idx + 1
    if len(buffer) >= min_chars:
        split_at = buffer.rfind(" ", 0, len(buffer))
        if split_at > 0:
            return split_at
    return None


async def iter_speakable_clauses(
    text_stream: AsyncIterator[str],
    *,
    min_chars: int = _DEFAULT_MIN_CLAUSE_CHARS,
) -> AsyncIterator[str]:
    """Buffer streaming text deltas into speakable clauses for TTS synthesis."""
    buffer = ""
    async for delta in text_stream:
        if not delta:
            continue
        buffer += delta
        while True:
            split_idx = _find_clause_split(buffer, min_chars)
            if split_idx is None:
                break
            clause = buffer[:split_idx].strip()
            buffer = buffer[split_idx:].lstrip()
            if clause:
                yield clause

    trailing = buffer.strip()
    if trailing:
        yield trailing


def _build_voice_config(voice_name: str) -> types.VoiceConfig:
    """Build a ``VoiceConfig`` targeting either a stored custom voice ID or a prebuilt voice."""
    if is_custom_voice_id(voice_name):
        return types.VoiceConfig(voice=voice_name.strip())
    return types.VoiceConfig(
        prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice_name),
    )


def _build_tts_config(voice_name: str, *, language_code: str | None = None) -> types.GenerateContentConfig:
    """Build a ``GenerateContentConfig`` requesting 24 kHz mono PCM audio for ``voice_name``.

    Omits ``language_code`` when blank so Gemini 3.8 TTS auto-detects language and
    preserves custom Voice Design accents instead of pulling them toward a default locale.
    """
    resolved_language = language_code.strip() if language_code and language_code.strip() else None
    return types.GenerateContentConfig(
        response_modalities=["AUDIO"],
        speech_config=types.SpeechConfig(
            language_code=resolved_language,
            voice_config=_build_voice_config(voice_name),
        ),
    )


def _build_tts_contents(text: str, prompt: str) -> list[types.Content]:
    """Build structured TTS ``Content`` separating spoken text from style metadata."""
    style = prompt.strip()
    speech_metadata = types.SpeechMetadata(style=style) if style else None
    return [
        types.Content(
            role="user",
            parts=[types.Part(text=text, speech_metadata=speech_metadata)],
        )
    ]


def _extract_audio_bytes(response: Any) -> list[bytes]:
    """Extract non-empty inline PCM byte chunks from one ``GenerateContentResponse``."""
    chunks: list[bytes] = []
    for candidate in getattr(response, "candidates", None) or ():
        content = getattr(candidate, "content", None)
        for part in getattr(content, "parts", None) or ():
            inline_data = getattr(part, "inline_data", None)
            data = getattr(inline_data, "data", None)
            if data:
                chunks.append(bytes(data))
    return chunks


async def _cancel_tasks(tasks: list[asyncio.Task[Any]]) -> None:
    """Cancel and drain any unfinished asyncio tasks safely."""
    pending = [task for task in tasks if not task.done()]
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


async def _drain_clause_queue(queue: _ClauseQueue) -> AsyncIterator[bytes]:
    """Yield PCM chunks from one clause queue in order, re-raising any synthesis error."""
    while True:
        item = await queue.get()
        if item is None:
            return
        if isinstance(item, Exception):
            raise item
        yield item


class GeminiTextToSpeech:
    """Async service for buffered and clause-pipelined speech using Vertex AI ``google.genai``."""

    def __init__(
        self,
        genai_client: genai.Client | None = None,
        *,
        max_concurrent_clauses: int = DEFAULT_MAX_CONCURRENT_CLAUSES,
    ) -> None:
        """Initialize the text-to-speech service with an optional pre-warmed ``genai.Client``."""
        self._genai_client: genai.Client | None = genai_client
        self._max_concurrent_clauses = max(1, max_concurrent_clauses)

    @property
    def client(self) -> genai.Client:
        """Return the shared Vertex ``genai.Client``, constructing it lazily if needed."""
        if self._genai_client is None:
            self._genai_client = build_vertex_client(location=settings.TTS_LOCATION)
        return self._genai_client

    def warmup(self) -> None:
        """Eagerly initialize the shared Vertex ``genai.Client`` during application lifespan."""
        _ = self.client

    async def synthesize_async(
        self,
        prompt: str,
        text: str,
        voice_name: str,
        model_name: str | None = None,
    ) -> bytes:
        """Asynchronously synthesize 24 kHz linear PCM audio from ``text``."""
        cleaned_text = text.strip()
        if not cleaned_text:
            return b""
        resolved_model = model_name or settings.TTS_MODEL
        response = await self.client.aio.models.generate_content(
            model=resolved_model,
            contents=_build_tts_contents(cleaned_text, prompt),
            config=_build_tts_config(voice_name, language_code=settings.TTS_LANGUAGE_CODE),
        )
        return b"".join(_extract_audio_bytes(response))

    async def synthesize(
        self,
        *,
        prompt: str,
        text: str,
        voice_name: str,
        model_name: str | None = None,
    ) -> bytes:
        """Protocol-compliant buffered speech synthesis."""
        return await self.synthesize_async(
            prompt=prompt,
            text=text,
            voice_name=voice_name,
            model_name=model_name,
        )

    async def _produce_clause_audio(
        self,
        clause: str,
        spec: _ClauseStreamSpec,
        out_queue: _ClauseQueue,
        semaphore: asyncio.Semaphore,
    ) -> None:
        """Stream one clause's PCM audio chunks into ``out_queue`` under ``semaphore``."""
        try:
            async with semaphore:
                stream = await self.client.aio.models.generate_content_stream(
                    model=spec.model_name,
                    contents=_build_tts_contents(clause, spec.prompt),
                    config=spec.config,
                )
                async for response in stream:
                    for audio_bytes in _extract_audio_bytes(response):
                        await out_queue.put(audio_bytes)
        except Exception as exc:  # noqa: BLE001
            await out_queue.put(exc)
        finally:
            await out_queue.put(None)

    async def _feed_clauses(
        self,
        first_clause: str,
        rest: AsyncIterator[str],
        spec: _ClauseStreamSpec,
        pipeline: asyncio.Queue[_ClauseQueue | None],
        tasks: list[asyncio.Task[None]],
    ) -> None:
        """Schedule bounded concurrent TTS tasks for each incoming clause in arrival order."""
        semaphore = asyncio.Semaphore(self._max_concurrent_clauses)

        def _schedule(clause_text: str) -> None:
            clause_queue: _ClauseQueue = asyncio.Queue()
            task = asyncio.create_task(self._produce_clause_audio(clause_text, spec, clause_queue, semaphore))
            tasks.append(task)
            pipeline.put_nowait(clause_queue)

        try:
            _schedule(first_clause)
            async for clause in rest:
                _schedule(clause)
        finally:
            await pipeline.put(None)

    async def synthesize_stream(
        self,
        *,
        prompt: str,
        text_stream: AsyncIterator[str],
        voice_name: str,
        model_name: str | None = None,
    ) -> AsyncIterator[bytes]:
        """Lazily synthesize clauses via pipelined ``generate_content_stream`` calls in strict order."""
        clauses = iter_speakable_clauses(text_stream)
        try:
            first_clause = await anext(clauses)
        except StopAsyncIteration:
            return

        spec = _ClauseStreamSpec(
            model_name=model_name or settings.TTS_MODEL,
            prompt=prompt,
            config=_build_tts_config(voice_name, language_code=settings.TTS_LANGUAGE_CODE),
        )
        pipeline: asyncio.Queue[_ClauseQueue | None] = asyncio.Queue()
        worker_tasks: list[asyncio.Task[None]] = []
        feeder = asyncio.create_task(self._feed_clauses(first_clause, clauses, spec, pipeline, worker_tasks))
        try:
            while True:
                clause_queue = await pipeline.get()
                if clause_queue is None:
                    return
                async for audio_bytes in _drain_clause_queue(clause_queue):
                    yield audio_bytes
        finally:
            await _cancel_tasks([feeder, *worker_tasks])
