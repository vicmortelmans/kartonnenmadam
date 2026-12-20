"""Text-to-speech client (Google Chirp3-HD, Dutch).

Google Cloud TTS returns a WAV when ``LINEAR16`` is requested.  The import is
lazy so the rest of the agent (and its unit tests) does not need the Google
client installed just to run text-only endpoints.
"""
from __future__ import annotations

import io
import logging
import wave
from typing import Protocol

from app.audio import normalize_tts_wav
from app.config import Settings

logger = logging.getLogger(__name__)


class TTSError(Exception):
    pass


class TTSClient(Protocol):
    def synthesize(self, text: str) -> bytes:
        ...


class GoogleTTS:
    def __init__(self, settings: Settings):
        try:
            from google.cloud import texttospeech
        except ImportError as exc:
            raise TTSError(
                "google-cloud-texttospeech is not installed"
            ) from exc
        self._texttospeech = texttospeech
        self.language = settings.tts_language
        self.voice = settings.tts_voice
        self.sample_rate = settings.tts_sample_rate
        try:
            self._client = texttospeech.TextToSpeechClient()
        except Exception as exc:  # noqa: BLE001 - credentials/network setup
            raise TTSError(f"Google TTS client setup failed: {exc}") from exc

    def synthesize(self, text: str) -> bytes:
        clean = text.strip()
        if not clean:
            raise TTSError("empty text")
        if len(clean) > 4500:
            raise TTSError("text too long for one TTS request")
        request = self._texttospeech
        try:
            response = self._client.synthesize_speech(
                input=request.SynthesisInput(text=clean),
                voice=request.VoiceSelectionParams(
                    language_code=self.language, name=self.voice
                ),
                audio_config=request.AudioConfig(
                    audio_encoding=request.AudioEncoding.LINEAR16,
                    sample_rate_hertz=self.sample_rate,
                ),
            )
        except Exception as exc:  # noqa: BLE001 - provider failure
            raise TTSError(f"Google TTS failed: {exc}") from exc
        audio = response.audio_content
        if not audio:
            raise TTSError("Google TTS returned no audio")
        if audio[:4] == b"RIFF" and audio[8:12] == b"WAVE":
            return normalize_tts_wav(audio)
        # Defensive fallback: LINEAR16 is documented as PCM, but the service
        # has returned a WAV header in practice.  Wrap raw PCM rather than
        # sending an unplayable stream to the Pi.
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(self.sample_rate)
            handle.writeframes(audio)
        return normalize_tts_wav(buffer.getvalue())
