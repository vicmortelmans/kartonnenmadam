"""Google Cloud Speech-to-Text provider (Dutch, short PTT utterances).

The Pi sends 48 kHz stereo WAV.  Google v1's synchronous recognizer is happier
with mono audio and silently returns no result for very short words, so this
provider downmixes, pads the end with silence and only then uploads.  Phrase
hints come from ``STT_PROMPT`` and are intentionally free of Groq's prompt
leakage problem: Google returns an empty result for silence/noise.
"""
from __future__ import annotations

import io
import re
import wave

import numpy as np

from app.config import Settings


class STTError(Exception):
    pass


class GoogleSTT:
    def __init__(self, settings: Settings):
        try:
            from google.cloud import speech
        except ImportError as exc:
            raise STTError("google-cloud-speech is not installed") from exc
        if not settings.google_application_credentials:
            raise STTError("Google STT credentials are not configured")
        self._speech = speech
        self._client = speech.SpeechClient()
        self.language = settings.stt_language or "nl-BE"
        self.prompt = settings.stt_prompt
        configured_model = (settings.google_stt_model or "").strip()
        self.model = (
            "" if configured_model.lower() in {"", "default"} else configured_model
        )
        self.min_seconds = 1.6

    def _prepare(self, audio: bytes) -> tuple[bytes, int]:
        with wave.open(io.BytesIO(audio), "rb") as source:
            channels = source.getnchannels()
            width = source.getsampwidth()
            rate = source.getframerate()
            frames = source.readframes(source.getnframes())
        if width != 2 or not frames:
            raise STTError("Google STT needs 16-bit PCM")
        samples = np.frombuffer(frames, dtype="<i2")
        if channels == 2:
            stereo = samples.reshape(-1, 2)
            left = stereo[:, 0]
            right = stereo[:, 1]
            # The ReSpeaker HAT can present the two capture channels with
            # opposite polarity.  Averaging then cancels speech.  Use the
            # stronger channel when they are clearly out of phase; otherwise
            # retain the normal average.
            left_energy = float(np.sqrt(np.mean(left.astype(np.float32) ** 2)))
            right_energy = float(np.sqrt(np.mean(right.astype(np.float32) ** 2)))
            correlation = 0.0
            if left_energy and right_energy:
                left_std = float(np.std(left.astype(np.float32)))
                right_std = float(np.std(right.astype(np.float32)))
                if left_std > 0 and right_std > 0:
                    correlation = float(np.corrcoef(
                        left.astype(np.float32), right.astype(np.float32)
                    )[0, 1])
            if correlation < 0.2:
                samples = right if right_energy >= left_energy else left
            else:
                samples = stereo.mean(axis=1)
        mono = samples.astype("<i2")
        min_samples = int(self.min_seconds * rate)
        if mono.size < min_samples:
            mono = np.concatenate(
                [mono, np.zeros(min_samples - mono.size, dtype="<i2")]
            )
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as target:
            target.setnchannels(1)
            target.setsampwidth(2)
            target.setframerate(rate)
            target.writeframes(mono.tobytes())
        return buffer.getvalue(), rate

    def transcribe(self, audio: bytes, language: str) -> str:
        if not audio:
            raise STTError("empty audio")
        content, rate = self._prepare(audio)
        config = self._speech.RecognitionConfig(
            encoding=self._speech.RecognitionConfig.AudioEncoding.LINEAR16,
            sample_rate_hertz=rate,
            language_code=(language or self.language or "nl-BE"),
            **({"model": self.model} if self.model else {}),
        )
        phrases = [
            part.strip()
            for part in re.split(r"[,;.\n]", self.prompt)
            if part.strip() and len(part.strip()) < 200
        ]
        if phrases:
            config.speech_contexts = [
                self._speech.SpeechContext(phrases=phrases, boost=10.0)
            ]
        try:
            response = self._client.recognize(
                config=config,
                audio=self._speech.RecognitionAudio(content=content),
            )
        except Exception as exc:  # noqa: BLE001 - provider failure
            raise STTError(f"Google STT failed: {exc}") from exc
        return " ".join(
            result.alternatives[0].transcript.strip()
            for result in response.results
            if result.alternatives
        ).strip()
