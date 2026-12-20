import io
import wave

import numpy as np

from app.audio import normalize_peak_wav, normalize_tts_wav


def _wav(amplitude: int, seconds: float = 0.1) -> bytes:
    rate = 16000
    sample = np.full(int(rate * seconds), amplitude, dtype="<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(sample.tobytes())
    return buffer.getvalue()


def _peak(audio: bytes) -> int:
    with wave.open(io.BytesIO(audio), "rb") as handle:
        frames = handle.readframes(handle.getnframes())
    return int(np.max(np.abs(np.frombuffer(frames, dtype="<i2").astype(np.int32))))


def test_normalizes_quiet_speech_without_clipping():
    normalized = normalize_peak_wav(_wav(2000))
    peak = _peak(normalized)
    assert 15000 <= peak <= 16500
    assert peak < 32767


def test_attenuates_loud_signal_toward_target():
    normalized = normalize_peak_wav(_wav(30000))
    assert 15000 <= _peak(normalized) <= 16500


def test_silence_is_left_unchanged():
    silence = _wav(0)
    assert normalize_peak_wav(silence) == silence


def test_tts_normalization_lifts_quiet_provider_take():
    # Google Chirp3-HD returned this peak level for the cached Dutch "Ja.".
    normalized = normalize_tts_wav(_wav(169))
    assert _peak(normalized) > 10_000
