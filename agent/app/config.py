"""Configuration from environment variables.

The defaults are safe for a LAN development instance.  Put real secrets in
``agent/.env`` (mode 600) or in the systemd/Docker environment; never commit
them.
"""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    db_path: str
    device_token: str
    host: str
    port: int
    log_level: str

    llm_base_url: str
    llm_model: str
    llm_model_quality: str
    stt_model: str
    tts_provider: str

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            db_path=os.environ.get("MADAM_DB_PATH", "data/madam.db"),
            device_token=os.environ.get("MADAM_DEVICE_TOKEN", ""),
            host=os.environ.get("MADAM_HOST", "0.0.0.0"),
            port=int(os.environ.get("MADAM_PORT", "8787")),
            log_level=os.environ.get("MADAM_LOG_LEVEL", "INFO"),
            llm_base_url=os.environ.get(
                "LLM_BASE_URL", "https://api.groq.com/openai/v1"
            ),
            llm_model=os.environ.get("LLM_MODEL", "openai/gpt-oss-20b"),
            llm_model_quality=os.environ.get(
                "LLM_MODEL_QUALITY", "openai/gpt-oss-120b"
            ),
            stt_model=os.environ.get(
                "STT_MODEL", "whisper-large-v3-turbo"
            ),
            tts_provider=os.environ.get("TTS_PROVIDER", "google"),
        )

    @property
    def auth_enabled(self) -> bool:
        return bool(self.device_token)
