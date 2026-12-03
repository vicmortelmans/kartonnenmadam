"""Local speaker embeddings via sherpa-onnx / WeSpeaker.

WeSpeaker VoxCeleb embeddings are language-independent enough for this hobby
use.  The model is optional and mounted read-only; if it is missing the
speaker endpoints report 503 and the rest of the agent still works.
"""
from __future__ import annotations

import io
import logging
import wave
from pathlib import Path
from typing import Protocol

import numpy as np

from app.config import Settings

logger = logging.getLogger(__name__)


class SpeakerError(Exception):
    pass


class SpeakerEmbedder(Protocol):
    model_name: str

    def embed(self, audio: bytes) -> np.ndarray:
        ...


def load_wav_16k_mono(audio: bytes) -> np.ndarray:
    """Decode a 16-bit WAV and resample it to 16 kHz mono float32."""
    with wave.open(io.BytesIO(audio), "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        rate = handle.getframerate()
        raw = handle.readframes(handle.getnframes())
    if width != 2:
        raise SpeakerError("speaker audio must be 16-bit PCM")
    if channels not in {1, 2}:
        raise SpeakerError("speaker audio must be mono or stereo")
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if channels == 2:
        samples = samples.reshape(-1, 2).mean(axis=1)
    if len(samples) == 0:
        raise SpeakerError("empty speaker audio")
    if rate != 16000:
        duration = len(samples) / float(rate)
        new_len = max(1, int(round(duration * 16000)))
        old_grid = np.linspace(0.0, 1.0, len(samples), endpoint=False)
        new_grid = np.linspace(0.0, 1.0, new_len, endpoint=False)
        samples = np.interp(
            new_grid, old_grid, samples
        ).astype(np.float32)
    return samples


class SherpaSpeakerEmbedder:
    def __init__(self, settings: Settings):
        try:
            import sherpa_onnx
        except ImportError as exc:
            raise SpeakerError(
                "sherpa-onnx is not installed"
            ) from exc
        model_path = Path(settings.speaker_model_path)
        if not model_path.is_file():
            raise SpeakerError(
                f"speaker model not found: {model_path}"
            )
        self.model_name = settings.speaker_model_name or model_path.stem
        self._sherpa = sherpa_onnx
        try:
            config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=str(model_path),
                num_threads=1,
                debug=False,
                provider="cpu",
            )
            self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
                config
            )
        except Exception as exc:  # noqa: BLE001 - model/runtime setup
            raise SpeakerError(
                f"sherpa-onnx speaker model failed: {exc}"
            ) from exc

    def embed(self, audio: bytes) -> np.ndarray:
        samples = load_wav_16k_mono(audio)
        if len(samples) < 16000 * 0.5:
            raise SpeakerError("speaker audio must be at least 0.5 s")
        stream = self._extractor.create_stream()
        stream.accept_waveform(16000, samples)
        stream.input_finished()
        if not self._extractor.is_ready(stream):
            raise SpeakerError("speaker embedding is not ready")
        vector = np.asarray(
            self._extractor.compute(stream), dtype=np.float32
        )
        if vector.size == 0:
            raise SpeakerError("speaker embedding is empty")
        norm = float(np.linalg.norm(vector))
        if norm == 0:
            raise SpeakerError("speaker embedding has zero norm")
        return vector / norm
