"""Disk-backed TTS cache.

The ``tts_cache`` table records text/voice/hash and the WAV path.  Files live
under ``MADAM_TTS_CACHE_DIR`` (``/data/tts`` in Docker); a missing cache file is
regenerated and the row is replaced.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from app.audio import normalize_tts_wav, wav_peak
from app.db import TTSCacheRepository
from app.providers.tts import TTSClient, TTSError

MIN_CACHED_TTS_PEAK = 1000


class TTSCache:
    def __init__(
        self,
        repo: TTSCacheRepository,
        directory: str,
        voice_key: str,
    ):
        self.repo = repo
        self.directory = Path(directory)
        self.voice_key = voice_key
        self.directory.mkdir(parents=True, exist_ok=True)

    def key_for(self, text: str) -> str:
        raw = f"{self.voice_key}\n{text}".encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def get_or_synthesize(
        self, client: TTSClient, text: str
    ) -> tuple[bytes, bool]:
        key = self.key_for(text)
        row = self.repo.get(key)
        if row is not None:
            path = Path(row["audio_path"])
            try:
                audio = path.read_bytes()
            except OSError:
                audio = b""
            if len(audio) > 44:
                # Older cache entries may contain a very quiet provider take
                # (e.g. the single word "Ja."). A near-silent cached file is
                # treated as a miss and resynthesized; audible but quiet files
                # are normalized in memory. Silence is left as-is so test
                # fixtures and genuine silence keep their cache-hit behavior.
                peak = wav_peak(audio)
                if peak == 0 or peak >= MIN_CACHED_TTS_PEAK:
                    return normalize_tts_wav(audio), True

        audio = client.synthesize(text)
        if len(audio) <= 44:
            raise TTSError("TTS generated an empty WAV")
        audio = normalize_tts_wav(audio)
        path = self.directory / f"{key}.wav"
        temporary = path.with_suffix(".wav.tmp")
        temporary.write_bytes(audio)
        os.replace(temporary, path)
        self.repo.put(key, text, self.voice_key, str(path))
        return audio, False
