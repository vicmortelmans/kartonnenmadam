"""General voice-assistant mode, separate from the deterministic word game.

This first version is intentionally modest:
* short, spoken Dutch replies;
* persistent conversation sessions;
* deterministic time/date/help/repeat tools;
* Groq for general free-form questions;
* the same STT/TTS/cache path as the game.

Side-effecting tools and device integrations come next.  Keeping this boundary
explicit prevents a general LLM from bypassing game state or authorization.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from app.audio import normalize_peak_wav
from app.config import Settings
from app.db import AssistantRepository
from app.models import AssistantResponse
from app.providers.llm import LLMClient
from app.providers.stt import STTClient, STTError
from app.providers.tts import TTSClient
from app.service import TurnUnavailable, validate_wav
from app.tts_cache import TTSCache

ASSISTANT_SYSTEM = """Je bent Kartonnen Madam, een Nederlandse stemassistent.
Antwoord in 1 of 2 korte, gesproken zinnen. Gebruik geen markdown, tabellen,
URL's of opsommingen. Verzin geen feiten; als je iets niet zeker weet, zeg dat
kort. Je kunt de tijd en datum noemen, korte uitleg geven en vragen om
verduidelijking. De speler kan ook een woordspel starten via de aparte spelmodus."""

MONTHS_NL = (
    "", "januari", "februari", "maart", "april", "mei", "juni",
    "juli", "augustus", "september", "oktober", "november", "december",
)
DAYS_NL = (
    "maandag", "dinsdag", "woensdag", "donderdag",
    "vrijdag", "zaterdag", "zondag",
)


def _now_local() -> datetime:
    try:
        return datetime.now(ZoneInfo("Europe/Brussels"))
    except Exception:  # noqa: BLE001 - missing tzdata fallback
        return datetime.now()


@dataclass
class AssistantTurnResult:
    session_id: str
    transcript: str
    reply: str
    audio: bytes
    tts_cached: bool
    stt_ms: float = 0.0
    agent_ms: float = 0.0
    tts_ms: float = 0.0


class AssistantService:
    def __init__(
        self,
        repo: AssistantRepository,
        settings: Settings,
        llm: LLMClient | None = None,
        stt: STTClient | None = None,
        tts: TTSClient | None = None,
        tts_cache: TTSCache | None = None,
    ):
        self.repo = repo
        self.settings = settings
        self.llm = llm
        self.stt = stt
        self.tts = tts
        self.tts_cache = tts_cache

    def _direct_reply(
        self, text: str, session: str
    ) -> tuple[str | None, str | None]:
        lower = text.strip().lower()
        command = lower.rstrip(".!?,;:")
        if command in {"help", "hulp", "wat kun je", "wat kan je"}:
            return (
                "tool:help",
                "Ik kan de tijd en datum noemen, korte vragen beantwoorden en "
                "zeggen wat ik hoor. Zeg bijvoorbeeld: hoe laat is het?",
            )
        if re.search(r"\b(hoe laat|welke tijd|de tijd|het uur)\b", lower):
            now = _now_local()
            return "tool:time", f"Het is {now.strftime('%H:%M')}."
        if re.search(r"\b(welke datum|de datum|welke dag|vandaag)\b", lower):
            now = _now_local()
            day = DAYS_NL[now.weekday()]
            month = MONTHS_NL[now.month]
            return (
                "tool:date",
                f"Het is vandaag {day} {now.day} {month} {now.year}.",
            )
        if command in {"herhaal", "herhaal dat", "zeg nog eens"}:
            history = self.repo.history(session, limit=20)
            for item in reversed(history):
                if item.get("role") == "assistant":
                    return "tool:repeat", str(item.get("text", ""))
            return "tool:repeat", "Ik heb nog niets gezegd."
        if command in {"stop", "stop maar", "stil"}:
            return "tool:stop", "Ik ben gestopt. Zeg help als je weer iets wilt."
        return None, None

    def handle_text(
        self,
        text: str,
        session_id: str | None = None,
        player_id: str | None = None,
    ) -> AssistantResponse:
        del player_id  # reserved for future per-player memory/tools
        session = self.repo.get_or_create(session_id)
        clean = text.strip()
        if not clean:
            return AssistantResponse(
                session_id=session,
                reply="Ik hoorde niets. Probeer het nog eens.",
            )
        history = self.repo.history(session, limit=8)
        tool, reply = self._direct_reply(clean, session)
        if reply is None:
            if self.llm is not None and self.settings.llm_enabled:
                try:
                    reply = self.llm.chat(ASSISTANT_SYSTEM, clean, history)
                except Exception:  # noqa: BLE001 - voice fallback
                    reply = (
                        "Ik kan die vraag nu niet beantwoorden. "
                        "Zeg help voor wat ik wel kan."
                    )
            else:
                reply = (
                    "De taalassistent is niet beschikbaar. "
                    "Zeg help voor de vaste mogelijkheden."
                )
        reply = reply.strip()
        self.repo.append(session, "user", clean)
        self.repo.append(session, "assistant", reply)
        return AssistantResponse(session_id=session, reply=reply, tool=tool)

    def turn(
        self,
        audio: bytes,
        session_id: str | None = None,
        player_id: str | None = None,
        language: str | None = None,
    ) -> AssistantTurnResult:
        if self.stt is None or self.tts is None or self.tts_cache is None:
            raise TurnUnavailable("STT or TTS is not configured")
        validate_wav(audio, self.settings.stt_max_upload_bytes)
        audio = normalize_peak_wav(audio)
        stt_language = (language or self.settings.stt_language).strip() or "nl"
        started = time.monotonic()
        transcript = self.stt.transcribe(audio, stt_language).strip()
        stt_ms = (time.monotonic() - started) * 1000
        if not transcript:
            raise STTError("no speech recognized")
        started = time.monotonic()
        response = self.handle_text(
            transcript, session_id=session_id, player_id=player_id
        )
        agent_ms = (time.monotonic() - started) * 1000
        started = time.monotonic()
        audio_bytes, cached = self.tts_cache.get_or_synthesize(
            self.tts, response.reply
        )
        tts_ms = (time.monotonic() - started) * 1000
        return AssistantTurnResult(
            session_id=response.session_id,
            transcript=transcript,
            reply=response.reply,
            audio=audio_bytes,
            tts_cached=cached,
            stt_ms=round(stt_ms, 1),
            agent_ms=round(agent_ms, 1),
            tts_ms=round(tts_ms, 1),
        )

        self.stt = stt
        self.tts = tts
        self.tts_cache = tts_cache
