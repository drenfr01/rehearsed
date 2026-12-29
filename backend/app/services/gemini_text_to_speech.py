"""Text-to-speech service using Google Cloud Gemini API with lazy StreamingSynthesize."""

from collections.abc import AsyncIterator

from google.cloud import texttospeech

from app.core.config import settings

PCM_SAMPLE_RATE_HZ = 24000
_DEFAULT_MIN_CLAUSE_CHARS = 48
_CLAUSE_PUNCTUATION = frozenset({".", "!", "?", ";", ":", "\n"})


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
    """Buffer streaming text deltas into speakable clauses for Cloud TTS."""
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


def _build_streaming_config(voice_name: str, model_name: str) -> texttospeech.StreamingSynthesizeConfig:
    """Build a 24 kHz linear PCM ``StreamingSynthesizeConfig``."""
    return texttospeech.StreamingSynthesizeConfig(
        voice=texttospeech.VoiceSelectionParams(
            language_code="en-US",
            name=voice_name,
            model_name=model_name,
        ),
        streaming_audio_config=texttospeech.StreamingAudioConfig(
            audio_encoding=texttospeech.AudioEncoding.PCM,
            sample_rate_hertz=PCM_SAMPLE_RATE_HZ,
        ),
    )


class GeminiTextToSpeech:
    """Async service for buffered and streaming speech using Google Cloud TTS."""

    def __init__(self, async_client: texttospeech.TextToSpeechAsyncClient | None = None) -> None:
        """Initialize the text-to-speech service with an optional pre-warmed async client."""
        self._async_client: texttospeech.TextToSpeechAsyncClient | None = async_client

    @property
    def async_client(self) -> texttospeech.TextToSpeechAsyncClient:
        """Return the shared async text-to-speech client, creating it lazily if needed."""
        if self._async_client is None:
            self._async_client = texttospeech.TextToSpeechAsyncClient()
        return self._async_client

    def warmup(self) -> None:
        """Eagerly initialize the shared async gRPC client during application lifespan."""
        _ = self.async_client

    async def synthesize_async(
        self,
        prompt: str,
        text: str,
        voice_name: str,
        model_name: str | None = None,
    ) -> bytes:
        """Asynchronously synthesize speech from the input text and return MP3 bytes."""
        resolved_model = model_name or settings.TTS_MODEL
        synthesis_input = texttospeech.SynthesisInput(text=text, prompt=prompt)
        voice = texttospeech.VoiceSelectionParams(
            language_code="en-US",
            name=voice_name,
            model_name=resolved_model,
        )
        audio_config = texttospeech.AudioConfig(audio_encoding=texttospeech.AudioEncoding.MP3)
        response = await self.async_client.synthesize_speech(
            input=synthesis_input,
            voice=voice,
            audio_config=audio_config,
        )
        return response.audio_content

    async def synthesize(self, *, prompt: str, text: str, voice_name: str) -> bytes:
        """Protocol-compliant buffered speech synthesis."""
        return await self.synthesize_async(prompt=prompt, text=text, voice_name=voice_name)

    async def synthesize_stream(
        self,
        *,
        prompt: str,
        text_stream: AsyncIterator[str],
        voice_name: str,
    ) -> AsyncIterator[bytes]:
        """Lazily open Cloud TTS ``StreamingSynthesize`` once the first speakable clause arrives."""
        clauses = iter_speakable_clauses(text_stream)
        try:
            first_clause = await anext(clauses)
        except StopAsyncIteration:
            return

        model_name = settings.TTS_MODEL

        async def _requests() -> AsyncIterator[texttospeech.StreamingSynthesizeRequest]:
            yield texttospeech.StreamingSynthesizeRequest(
                streaming_config=_build_streaming_config(voice_name, model_name),
            )
            yield texttospeech.StreamingSynthesizeRequest(
                input=texttospeech.StreamingSynthesisInput(text=first_clause, prompt=prompt),
            )
            async for clause in clauses:
                yield texttospeech.StreamingSynthesizeRequest(
                    input=texttospeech.StreamingSynthesisInput(text=clause),
                )

        responses = await self.async_client.streaming_synthesize(requests=_requests())
        async for response in responses:
            if response.audio_content:
                yield response.audio_content
