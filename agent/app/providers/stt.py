"""Speech-to-text client (Groq Whisper first).

The Pi sends a short WAV; the agent alone holds the provider key.  This module
does not touch game state — it only turns audio into text.
"""
from __future__ import annotations

import logging
import time
from typing import Protocol

import httpx

from app.config import Settings

logger = logging.getLogger(__name__)


class STTError(Exception):
    pass


class STTClient(Protocol):
    def transcribe(self, audio: bytes, language: str) -> str:
        ...


class GroqSTT:
    def __init__(self, settings: Settings):
        self.base_url = settings.stt_base_url.rstrip("/")
        self.api_key = settings.llm_api_key
        self.model = settings.stt_model
        self.timeout = settings.stt_timeout
        if not self.api_key:
            raise STTError("no Groq API key configured")

    def transcribe(self, audio: bytes, language: str) -> str:
        if not audio:
            raise STTError("empty audio")
        headers = {"Authorization": f"Bearer {self.api_key}"}
        data = {
            "model": self.model,
            "language": (language or "nl").split("-")[0].lower(),
            "response_format": "json",
            "temperature": "0",
        }
        files = {"file": ("turn.wav", audio, "audio/wav")}
        last_error: Exception | None = None
        for attempt in (1, 2):
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    response = client.post(
                        f"{self.base_url}/audio/transcriptions",
                        headers=headers,
                        data=data,
                        files=files,
                    )
                if response.status_code in {429, 500, 502, 503, 504}:
                    last_error = STTError(
                        f"STT HTTP {response.status_code}: "
                        f"{response.text[:200]}"
                    )
                    if attempt == 1:
                        time.sleep(0.7)
                        continue
                if response.status_code >= 400:
                    raise STTError(
                        f"STT HTTP {response.status_code}: "
                        f"{response.text[:200]}"
                    )
                try:
                    payload = response.json()
                except ValueError as exc:
                    raise STTError(
                        f"invalid STT response: {response.text[:200]}"
                    ) from exc
                text = payload.get("text")
                if not isinstance(text, str):
                    raise STTError(f"unexpected STT response: {payload}")
                return text.strip()
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt == 1:
                    time.sleep(0.7)
                    continue
                break
        raise STTError(f"STT request failed: {last_error}")
