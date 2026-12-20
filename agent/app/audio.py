"""Small audio helpers for the STT boundary.

The Pi's analog capture gain is fixed, while speakers vary a lot in level.  A
soft take can be 15-20 dB below a loud one; STT providers are noticeably less
reliable there.  Normalize the *peak* (not the average) before transcription,
with a bounded gain so a silent/noisy take is not amplified indefinitely.
"""
from __future__ import annotations

import io
import wave

import numpy as np


def wav_peak(audio: bytes) -> int:
    """Return the absolute peak of a 16-bit PCM WAV, or 0 if it is empty."""
    if not audio:
        return 0
    try:
        with wave.open(io.BytesIO(audio), "rb") as source:
            frames = source.readframes(source.getnframes())
    except (wave.Error, EOFError):
        return 0
    if not frames:
        return 0
    samples = np.frombuffer(frames, dtype="<i2")
    return int(np.max(np.abs(samples.astype(np.int32)))) if samples.size else 0


def normalize_peak_wav(
    audio: bytes,
    *,
    target_peak: float = 0.5,
    max_gain: float = 8.0,
) -> bytes:
    """Return a 16-bit PCM WAV with its absolute peak near ``target_peak``.

    ``target_peak`` is a fraction of full scale (0.5 = about -6 dBFS).  Quiet
    speech is lifted by at most ``max_gain``; loud/clipped takes are attenuated.
    Silence is returned unchanged.
    """
    if not audio:
        return audio
    with wave.open(io.BytesIO(audio), "rb") as source:
        channels = source.getnchannels()
        width = source.getsampwidth()
        rate = source.getframerate()
        frames = source.readframes(source.getnframes())
    if width != 2 or not frames:
        return audio
    samples = np.frombuffer(frames, dtype="<i2")
    peak = int(np.max(np.abs(samples.astype(np.int32)))) if samples.size else 0
    if peak == 0:
        return audio
    target = max(1.0, min(1.0, target_peak) * 32767.0)
    gain = target / peak
    gain = min(gain, max_gain)
    if abs(gain - 1.0) < 0.01:
        return audio
    normalized = np.clip(
        samples.astype(np.float32) * gain, -32768, 32767
    ).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as target_wav:
        target_wav.setnchannels(channels)
        target_wav.setsampwidth(2)
        target_wav.setframerate(rate)
        target_wav.writeframes(normalized.tobytes())
    return buffer.getvalue()


def normalize_tts_wav(
    audio: bytes,
    *,
    target_peak: float = 0.9,
    max_gain: float = 256.0,
) -> bytes:
    """Normalize a TTS WAV to an audible, consistent level.

    Google Chirp3-HD occasionally returns a valid but extremely quiet WAV for
    very short utterances (for example the single word ``Ja.``).  The file is
    otherwise playable, so amplifying it is preferable to speaking an audible
    silence.  ``max_gain`` bounds amplification of pure noise; silence remains
    untouched.
    """
    return normalize_peak_wav(
        audio, target_peak=target_peak, max_gain=max_gain
    )
