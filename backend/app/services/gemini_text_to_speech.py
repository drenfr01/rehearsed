"""Text-to-speech service using Google Cloud Gemini API."""

from collections.abc import AsyncIterator

from google.cloud import texttospeech

from app.core.config import settings


class GeminiTextToSpeech:
    """Service for synthesizing speech using Google Cloud Text-to-Speech."""

    def __init__(self) -> None:
        """Initialize the text-to-speech service."""
        self._client = None
        self._async_client = None

    @property
    def client(self):
        """Lazy-load the sync text-to-speech client on first access."""
        if self._client is None:
            self._client = texttospeech.TextToSpeechClient()
        return self._client

    @property
    def async_client(self):
        """Lazy-load the async text-to-speech client on first access."""
        if self._async_client is None:
            self._async_client = texttospeech.TextToSpeechAsyncClient()
        return self._async_client

    async def synthesize_async(
        self,
        prompt: str,
        text: str,
        voice_name: str,
        model_name: str | None = None,
    ) -> bytes:
        """Asynchronously synthesize speech from the input text and return bytes."""
        if model_name is None:
            model_name = settings.TTS_MODEL
        synthesis_input = texttospeech.SynthesisInput(text=text, prompt=prompt)
        voice = texttospeech.VoiceSelectionParams(
            language_code="en-US",
            name=voice_name,
            model_name=model_name,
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
        """Protocol-compliant streaming synthesis stub (upgraded to StreamingSynthesize in PR 6d)."""
        chunks: list[str] = []
        async for chunk in text_stream:
            if chunk:
                chunks.append(chunk)
        full_text = "".join(chunks).strip()
        if not full_text:
            return
        yield await self.synthesize(prompt=prompt, text=full_text, voice_name=voice_name)
