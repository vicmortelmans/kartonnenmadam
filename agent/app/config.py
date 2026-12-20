"""Configuration from environment variables.

The defaults are safe for a LAN development instance.  Put real secrets in
``agent/.env`` (mode 600) or in the systemd/Docker environment; never commit
them.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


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
    google_stt_model: str = "command_and_search"

    llm_api_key: str = ""
    llm_timeout: float = 20.0
    llm_temperature: float = 0.3
    llm_max_tokens: int = 200
    llm_narrate: bool = True
    llm_quality: bool = False
    llm_reasoning_effort: str = "low"

    assistant_backend: str = "legacy"
    cline_base_url: str = "http://cline-agent:8790"
    cline_timeout: float = 180.0
    internal_token: str = ""

    stt_provider: str = "groq"
    stt_base_url: str = "https://api.groq.com/openai/v1"
    stt_language: str = "nl"
    stt_prompt: str = ""
    stt_timeout: float = 30.0
    stt_max_upload_bytes: int = 15_000_000

    tts_language: str = "nl-BE"
    tts_voice: str = "nl-BE-Chirp3-HD-Achernar"
    tts_sample_rate: int = 24000
    tts_cache_dir: str = ""
    tts_timeout: float = 20.0
    google_application_credentials: str = ""

    search_url: str = "http://127.0.0.1:8890/search"
    search_results: int = 3
    search_timeout: float = 8.0
    fetch_timeout: float = 10.0
    fetch_max_bytes: int = 2_000_000
    fetch_max_chars: int = 6000
    web_cache_ttl: int = 600
    web_user_agent: str = (
        "KartonnenMadam/0.4 (+https://github.com/vic/kartonnenmadam)"
    )

    skill_dir: str = ""

    speaker_model_path: str = (
        "models/wespeaker_en_voxceleb_resnet34.onnx"
    )
    speaker_model_name: str = "wespeaker_en_voxceleb_resnet34"
    speaker_threshold: float = 0.80

    @classmethod
    def from_env(cls) -> "Settings":
        def as_bool(name: str, default: bool) -> bool:
            value = os.environ.get(name)
            if value is None:
                return default
            return value.strip().lower() not in {"0", "false", "no", "off"}

        llm_api_key = os.environ.get("LLM_API_KEY", "").strip()
        key_file = os.environ.get("LLM_API_KEY_FILE", "").strip()
        if not llm_api_key and key_file:
            try:
                llm_api_key = Path(key_file).expanduser().read_text(
                    encoding="utf-8"
                ).strip()
            except OSError:
                llm_api_key = ""
        if not llm_api_key:
            llm_api_key = os.environ.get("GROQ_API_KEY", "").strip()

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
            google_stt_model=os.environ.get(
                "GOOGLE_STT_MODEL", "command_and_search"
            ).strip()
            or "command_and_search",
            tts_provider=os.environ.get("TTS_PROVIDER", "google"),
            llm_api_key=llm_api_key,
            llm_timeout=float(os.environ.get("LLM_TIMEOUT", "20")),
            llm_temperature=float(
                os.environ.get("LLM_TEMPERATURE", "0.3")
            ),
            llm_max_tokens=int(os.environ.get("LLM_MAX_TOKENS", "200")),
            llm_narrate=as_bool("MADAM_LLM_NARRATE", True),
            llm_quality=as_bool("MADAM_LLM_QUALITY", False),
            llm_reasoning_effort=os.environ.get(
                "LLM_REASONING_EFFORT", "low"
            ),
            assistant_backend=os.environ.get(
                "ASSISTANT_BACKEND", "legacy"
            ),
            cline_base_url=os.environ.get(
                "CLINE_BASE_URL", "http://cline-agent:8790"
            ),
            cline_timeout=float(os.environ.get("CLINE_TIMEOUT", "180")),
            internal_token=os.environ.get("MADAM_INTERNAL_TOKEN", ""),
            stt_provider=os.environ.get("STT_PROVIDER", "groq"),
            stt_base_url=os.environ.get(
                "STT_BASE_URL",
                os.environ.get(
                    "LLM_BASE_URL", "https://api.groq.com/openai/v1"
                ),
            ),
            stt_language=os.environ.get("STT_LANGUAGE", "nl"),
            stt_prompt=os.environ.get("STT_PROMPT", ""),
            stt_timeout=float(os.environ.get("STT_TIMEOUT", "30")),
            stt_max_upload_bytes=int(
                os.environ.get("MADAM_MAX_AUDIO_BYTES", "15000000")
            ),
            tts_language=os.environ.get("TTS_LANGUAGE", "nl-BE"),
            tts_voice=os.environ.get(
                "TTS_VOICE", "nl-BE-Chirp3-HD-Achernar"
            ),
            tts_sample_rate=int(os.environ.get("TTS_SAMPLE_RATE", "24000")),
            tts_cache_dir=os.environ.get("MADAM_TTS_CACHE_DIR", ""),
            tts_timeout=float(os.environ.get("TTS_TIMEOUT", "20")),
            google_application_credentials=os.environ.get(
                "GOOGLE_APPLICATION_CREDENTIALS", ""
            ),
            search_url=os.environ.get(
                "MADAM_SEARCH_URL", "http://127.0.0.1:8890/search"
            ),
            search_results=int(os.environ.get("MADAM_SEARCH_RESULTS", "3")),
            search_timeout=float(
                os.environ.get("MADAM_SEARCH_TIMEOUT", "8")
            ),
            fetch_timeout=float(os.environ.get("MADAM_FETCH_TIMEOUT", "10")),
            fetch_max_bytes=int(
                os.environ.get("MADAM_FETCH_MAX_BYTES", "2000000")
            ),
            fetch_max_chars=int(
                os.environ.get("MADAM_FETCH_MAX_CHARS", "6000")
            ),
            web_cache_ttl=int(os.environ.get("MADAM_WEB_CACHE_TTL", "600")),
            web_user_agent=os.environ.get(
                "MADAM_WEB_USER_AGENT",
                "KartonnenMadam/0.4 (+https://github.com/vic/kartonnenmadam)",
            ),
            skill_dir=os.environ.get("MADAM_SKILL_DIR", ""),
            speaker_model_path=os.environ.get(
                "SPEAKER_MODEL_PATH",
                "models/wespeaker_en_voxceleb_resnet34.onnx",
            ),
            speaker_model_name=os.environ.get(
                "SPEAKER_MODEL_NAME", "wespeaker_en_voxceleb_resnet34"
            ),
            speaker_threshold=float(
                os.environ.get("SPEAKER_THRESHOLD", "0.80")
            ),
        )

    @property
    def auth_enabled(self) -> bool:
        return bool(self.device_token)

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_api_key)

    @property
    def stt_enabled(self) -> bool:
        if self.stt_provider == "groq":
            return bool(self.llm_api_key)
        if self.stt_provider == "google":
            return bool(self.google_application_credentials)
        return False

    @property
    def tts_enabled(self) -> bool:
        return (
            self.tts_provider == "google"
            and bool(self.google_application_credentials)
        )

    @property
    def tts_cache_path(self) -> str:
        if self.tts_cache_dir:
            return self.tts_cache_dir
        return str(Path(self.db_path).resolve().parent / "tts")

    @property
    def speaker_enabled(self) -> bool:
        return bool(self.speaker_model_path)

    @property
    def web_enabled(self) -> bool:
        return bool(self.search_url)

    @property
    def skills_enabled(self) -> bool:
        return bool(self.skill_dir)

