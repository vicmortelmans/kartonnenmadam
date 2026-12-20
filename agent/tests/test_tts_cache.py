import io
import wave

import numpy as np

from app.tts_cache import TTSCache


class MemoryRepo:
    def __init__(self):
        self.rows = {}

    def get(self, key):
        return self.rows.get(key)

    def put(self, key, text, voice, audio_path):
        self.rows[key] = {
            "hash": key,
            "text": text,
            "voice": voice,
            "audio_path": audio_path,
        }


class QuietTTS:
    def __init__(self):
        self.calls = 0

    def synthesize(self, text):
        self.calls += 1
        return _wav(169)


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


def test_new_tts_audio_is_normalized_before_caching(tmp_path):
    repo = MemoryRepo()
    tts = QuietTTS()
    cache = TTSCache(repo, str(tmp_path), "voice")

    audio, cached = cache.get_or_synthesize(tts, "Ja.")

    assert cached is False
    assert tts.calls == 1
    assert _peak(audio) > 10_000
    assert _peak(next((tmp_path).glob("*.wav")).read_bytes()) > 10_000


def test_existing_quiet_cache_entry_is_resynthesized(tmp_path):
    repo = MemoryRepo()
    tts = QuietTTS()
    cache = TTSCache(repo, str(tmp_path), "voice")
    text = "Ja."
    key = cache.key_for(text)
    path = tmp_path / f"{key}.wav"
    path.write_bytes(_wav(169))
    repo.put(key, text, "voice", str(path))

    audio, cached = cache.get_or_synthesize(tts, text)

    assert cached is False
    assert tts.calls == 1
    assert _peak(audio) > 10_000
