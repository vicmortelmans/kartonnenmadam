"""Application service: game lifecycle and the text-only agent loop."""
from __future__ import annotations

import io
import logging
import time
import uuid
import wave
from dataclasses import dataclass
from typing import Any

from app.audio import normalize_peak_wav
from app.config import Settings
from app.db import GameRepository
from app.game.registry import get_engine
from app.models import (
    ActionResultResponse,
    AgentRequest,
    AgentResponse,
    CreateGameRequest,
    GameResponse,
)
from app.providers.llm import LLMClient
from app.providers.stt import STTClient, STTError
from app.providers.tts import TTSClient
from app.tts_cache import TTSCache

logger = logging.getLogger(__name__)


class GameNotFound(Exception):
    pass


class TurnUnavailable(Exception):
    pass


class AudioValidationError(ValueError):
    pass


@dataclass
class TurnResult:
    transcript: str
    reply: str
    game_id: str | None
    state: dict[str, Any] | None
    audio: bytes
    tts_cached: bool
    stt_ms: float = 0.0
    agent_ms: float = 0.0
    tts_ms: float = 0.0


def validate_wav(audio: bytes, max_bytes: int) -> None:
    """Accept only short 16-bit WAV files, which keeps provider cost bounded."""
    if len(audio) > max_bytes:
        raise AudioValidationError("audio file is too large")
    if len(audio) < 44:
        raise AudioValidationError("audio file is too short")
    try:
        with wave.open(io.BytesIO(audio), "rb") as handle:
            channels = handle.getnchannels()
            width = handle.getsampwidth()
            rate = handle.getframerate()
            frames = handle.getnframes()
    except (wave.Error, EOFError) as exc:
        raise AudioValidationError("audio is not a valid WAV file") from exc
    if channels not in {1, 2}:
        raise AudioValidationError("WAV must be mono or stereo")
    if width != 2:
        raise AudioValidationError("WAV must be 16-bit PCM")
    if rate < 8000 or rate > 48000:
        raise AudioValidationError("unsupported WAV sample rate")
    duration = frames / rate if rate else 0
    if duration < 0.2 or duration > 30:
        raise AudioValidationError("WAV duration must be 0.2–30 seconds")


HELP = (
    "Ik ben de Kartonnen Madam-agent. Maak een spel met POST /v1/games, "
    "stuur dan een woord, 'pas', 'status' of 'stop'. "
    "Voorbeeld: {\"text\":\"aap\",\"game_id\":\"...\",\"player_id\":\"p1\"}."
)

# STT tests consistently returned "pa" for "pas" and "stoppen" for "stop".
# Keep this list deliberately small and command-only: never silently rewrite
# arbitrary game words, because that could award points for the wrong word.
COMMAND_ALIASES = {
    "pa": "pas",
    "stopp": "stop",
    "stoppen": "stop",
    "eindigen": "stop",
}


def normalized_command(text: str) -> str:
    value = text.strip().lower().rstrip(".!?,;:")
    return COMMAND_ALIASES.get(value, value)

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "submit_word",
            "description": "Dien het woord in dat de huidige speler noemt.",
            "parameters": {
                "type": "object",
                "properties": {
                    "word": {
                        "type": "string",
                        "description": "Alleen het woord, zonder uitleg.",
                    }
                },
                "required": ["word"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pass_turn",
            "description": "De huidige speler past.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_status",
            "description": "Vraag de stand en de beurt op.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "end_game",
            "description": "Beëindig het spel.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]

DECISION_SYSTEM = """Je bent de spelleider van het laatste-letter-spel.
Spelregels: het onderwerp ligt vast; elk volgend woord begint met de laatste
letter van het vorige woord; woorden mogen niet herhaald worden; één punt per
letter; 'pas' slaat een beurt over; 'stop' beëindigt het spel.

Kies precies één tool die past bij de tekst van de speler:
- submit_word(word) als de speler een woord noemt;
- pass_turn() als de speler past;
- get_status() als de speler naar de stand of de beurt vraagt;
- end_game() als de speler wil stoppen.
Geef geen scores of state terug; de spelengine beslist. Als de tekst geen
duidelijke spelactie is, kies get_status()."""

NARRATION_SYSTEM = """Je bent de spelleider van het laatste-letter-spel.
Herschrijf de gegeven uitslag in 1 of 2 korte, gesproken Nederlandse zinnen.
Speel zelf niet mee en geef geen nieuw woord; herhaal alleen de uitslag.
Verander niets aan scores, beurt of regels; verzin geen nieuwe feiten. Noem
hoogstens de zojuist gezette stap en wat de volgende speler moet doen."""


class GameService:
    def __init__(
        self,
        repo: GameRepository,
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


    def create_game(self, request: CreateGameRequest) -> GameResponse:
        engine = get_engine(request.game_type)
        state = engine.initial_state(
            players=request.players,
            subject=request.subject,
            language=request.language,
            max_turns=request.max_turns,
        )
        game_id = uuid.uuid4().hex[:12]
        self.repo.create_game(
            game_id, engine.game_type, engine.rules_version, state
        )
        for player in state["players"]:
            self.repo.ensure_player(player["id"], player["name"])
        self.repo.upsert_scores(game_id, state["players"])
        return GameResponse(
            game_id=game_id,
            narration=engine.start_narration(state),
            state=engine.public_state(state),
        )

    def _load(self, game_id: str) -> tuple[Any, dict[str, Any]]:
        row = self.repo.get_game(game_id)
        if row is None:
            raise GameNotFound(game_id)
        engine = get_engine(row["game_type"])
        return engine, row["state"]

    def get_game(self, game_id: str) -> GameResponse:
        engine, state = self._load(game_id)
        return GameResponse(
            game_id=game_id,
            narration=engine.status_narration(state),
            state=engine.public_state(state),
        )

    def apply_action(
        self, game_id: str, player_id: str, action: dict[str, Any]
    ) -> ActionResultResponse:
        engine, state = self._load(game_id)
        result = engine.apply(state, player_id, action)
        self.repo.save_game(game_id, result.state)
        self.repo.record_turn(
            game_id=game_id,
            turn_number=int(result.state.get("turn_number", 0)),
            player_id=player_id,
            action=action,
            accepted=result.accepted,
            reason=result.reason,
            score_delta=result.score_delta,
            narration=result.narration,
        )
        self.repo.upsert_scores(game_id, result.state["players"])
        return ActionResultResponse(
            game_id=game_id,
            accepted=result.accepted,
            reason=result.reason,
            score_delta=result.score_delta,
            narration=result.narration,
            state=engine.public_state(result.state),
        )

    def agent_text(self, request: AgentRequest) -> AgentResponse:
        if not request.game_id:
            return AgentResponse(game_id=None, reply=HELP)
        engine, state = self._load(request.game_id)
        if self._is_simple_command(request.text):
            return self._agent_text_rules(request, engine, state)
        if self.llm is not None and self.settings.llm_enabled:
            try:
                return self._agent_text_llm(request, engine, state)
            except Exception as exc:  # noqa: BLE001 - provider fallback
                logger.warning("LLM agent failed; using rules: %s", exc)
        return self._agent_text_rules(request, engine, state)

    def turn(
        self,
        audio: bytes,
        game_id: str | None = None,
        player_id: str | None = None,
        language: str | None = None,
    ) -> TurnResult:
        """WAV in → transcript → agent reply → cached TTS WAV out."""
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
        response = self.agent_text(
            AgentRequest(
                text=transcript,
                game_id=game_id,
                player_id=player_id,
            )
        )
        agent_ms = (time.monotonic() - started) * 1000
        started = time.monotonic()
        audio_bytes, cached = self.tts_cache.get_or_synthesize(
            self.tts, response.reply
        )
        tts_ms = (time.monotonic() - started) * 1000
        return TurnResult(
            transcript=transcript,
            reply=response.reply,
            game_id=response.game_id,
            state=response.state,
            audio=audio_bytes,
            tts_cached=cached,
            stt_ms=round(stt_ms, 1),
            agent_ms=round(agent_ms, 1),
            tts_ms=round(tts_ms, 1),
        )

    def _is_simple_command(self, text: str) -> bool:
        """Explicit commands and single words bypass the LLM."""
        stripped = text.strip()
        command = normalized_command(stripped)
        if command in {
            "help", "?", "hulp",
            "status", "score", "scores", "stand",
            "stop", "einde", "end", "klaar",
            "pas", "pass",
        }:
            return True
        if self._is_word_phrase(stripped):
            return True
        return bool(stripped) and not any(c.isspace() for c in stripped)

    def _is_word_phrase(self, text: str) -> bool:
        """Recognise the short voice forms that unambiguously contain one word."""
        lowered = text.strip().lower()
        for prefix in (
            "ik zeg ",
            "het woord is ",
            "woord:",
            "woord: ",
            "zeg:",
            "zeg ",
        ):
            if lowered.startswith(prefix):
                candidate = text.strip()[len(prefix):].strip()
                return bool(candidate) and not any(
                    char.isspace() for char in candidate
                )
        return False


    def _agent_text_rules(
        self, request: AgentRequest, engine: Any, state: dict[str, Any]
    ) -> AgentResponse:
        view = engine.public_state(state)

        player_id = request.player_id or view.get("current_player")
        text = request.text.strip()
        lowered = text.lower()
        command = normalized_command(text)

        if command in {"help", "?", "hulp"}:
            return AgentResponse(
                game_id=request.game_id, reply=HELP, state=view
            )
        if command in {"status", "score", "scores", "stand"}:
            return AgentResponse(
                game_id=request.game_id,
                reply=engine.status_narration(state),
                state=view,
            )
        if command in {"stop", "einde", "end", "klaar"}:
            result = self.apply_action(
                request.game_id, player_id, {"type": "end_game"}
            )
            return AgentResponse(
                game_id=request.game_id,
                reply=result.narration,
                state=result.state,
            )
        if command in {"pas", "pass"}:
            result = self.apply_action(
                request.game_id, player_id, {"type": "pass"}
            )
            return AgentResponse(
                game_id=request.game_id,
                reply=result.narration,
                state=result.state,
            )

        word = text
        for prefix in (
            "woord:",
            "woord: ",
            "zeg:",
            "zeg ",
            "ik zeg ",
            "het woord is ",
        ):
            if lowered.startswith(prefix):
                word = text[len(prefix):].strip()
                break
        if word and not any(char.isspace() for char in word):
            word = word.strip().strip(".!?,;:\"'")
        if word and not any(char.isspace() for char in word):
            result = self.apply_action(
                request.game_id,
                player_id,
                {"type": "submit_word", "word": word},
            )
            return AgentResponse(
                game_id=request.game_id,
                reply=result.narration,
                state=result.state,
            )

        return AgentResponse(
            game_id=request.game_id,
            reply=(
                "Zeg één woord, of 'pas', 'status' of 'stop'. "
                + engine.status_narration(state)
            ),
            state=view,
        )

    def _state_summary(self, state: dict[str, Any]) -> str:
        current = None
        if state.get("status") == "active":
            current_id = state["order"][state["current_index"]]
            current = next(
                p for p in state["players"] if p["id"] == current_id
            )
        scores = ", ".join(
            f"{p['name']} {p['score']}" for p in state["players"]
        )
        used = ", ".join(state.get("used_words", [])[-15:]) or "-"
        required = state.get("required_letter") or "vrij woord"
        turn = f"{state.get('turn_number', 0)}/{state.get('max_turns')}"
        who = f"{current['name']} ({current['id']})" if current else "geen"
        return (
            f"Onderwerp: {state.get('subject')}\n"
            f"Speler aan de beurt: {who}\n"
            f"Vereiste letter: {required}\n"
            f"Scores: {scores}\n"
            f"Gebruikte woorden (laatste 15): {used}\n"
            f"Beurt: {turn}; status: {state.get('status')}; "
            f"vrije keuze: {state.get('free_choice')}"
        )

    def _decision_prompt(self, state: dict[str, Any], player_id: str) -> str:
        return (
            "Spelstate:\n"
            + self._state_summary(state)
            + f"\n\nDe tekst is afkomstig van speler {player_id}. "
            "Kies één tool. Als er een woord genoemd wordt, geef alleen dat "
            "woord door aan submit_word."
        )

    def _narration_prompt(self, result: Any) -> str:
        return (
            "Deterministische uitslag:\n"
            f"geaccepteerd={result.accepted}; reden={result.reason}; "
            f"punten={result.score_delta}\n"
            f"basisnarratie: {result.narration}\n\n"
            "Spelstate na de stap:\n"
            + self._state_summary_from_view(result.state)
        )

    def _state_summary_from_view(self, view: dict[str, Any]) -> str:
        scores = ", ".join(
            f"{p['name']} {p['score']}" for p in view.get("players", [])
        )
        used = ", ".join(view.get("used_words", [])[-15:]) or "-"
        return (
            f"Onderwerp: {view.get('subject')}; "
            f"speler aan de beurt: {view.get('current_player')}; "
            f"vereiste letter: {view.get('required_letter') or 'vrij'}; "
            f"scores: {scores}; gebruikt: {used}; "
            f"status: {view.get('status')}"
        )

    def _player_name(self, view: dict[str, Any], player_id: str | None) -> str:
        for player in view.get("players", []):
            if player.get("id") == player_id:
                return str(player.get("name", ""))
        return ""

    def _narration_is_safe(self, text: str, result: Any) -> bool:
        """Reject LLM prose that misses the deterministic facts."""
        lower = text.lower()
        view = result.state
        if view.get("status") == "finished":
            if not any(word in lower for word in ("afgelopen", "einde", "klaar")):
                return False
            names = [
                self._player_name(view, pid).lower()
                for pid in view.get("winners", [])
                if self._player_name(view, pid)
            ]
            if names and not any(name in lower for name in names):
                return False
            return True
        if result.reason == "pas":
            if "pas" not in lower:
                return False
            next_name = self._player_name(
                view, view.get("current_player")
            ).lower()
            if next_name and next_name not in lower:
                return False
            return True
        if result.accepted and result.reason is None:
            word = str(view.get("last_word", "")).lower()
            if word and word not in lower:
                return False
            next_name = self._player_name(
                view, view.get("current_player")
            ).lower()
            if next_name and next_name not in lower:
                return False
            required = view.get("required_letter")
            if required and required not in lower:
                return False
            return True
        required = view.get("required_letter")
        if required and required not in lower:
            return False
        return True


    def _agent_text_llm(
        self, request: AgentRequest, engine: Any, state: dict[str, Any]
    ) -> AgentResponse:
        if self.llm is None:
            return self._agent_text_rules(request, engine, state)
        view = engine.public_state(state)
        if state.get("status") != "active":
            return AgentResponse(
                game_id=request.game_id,
                reply=engine.status_narration(state),
                state=view,
            )
        player_id = request.player_id or view.get("current_player")
        if not player_id:
            return AgentResponse(
                game_id=request.game_id, reply=HELP, state=view
            )

        decision = self.llm.decide(
            self._decision_prompt(state, player_id), request.text, TOOLS
        )
        if decision is None:
            return self._agent_text_rules(request, engine, state)

        if decision.name == "get_status":
            return AgentResponse(
                game_id=request.game_id,
                reply=engine.status_narration(state),
                state=view,
            )
        if decision.name == "submit_word":
            word = str(decision.arguments.get("word", "")).strip()
            if not word:
                return AgentResponse(
                    game_id=request.game_id,
                    reply=(
                        "Ik hoorde geen woord. "
                        + engine.status_narration(state)
                    ),
                    state=view,
                )
            action = {"type": "submit_word", "word": word}
        elif decision.name == "pass_turn":
            action = {"type": "pass"}
        elif decision.name == "end_game":
            action = {"type": "end_game"}
        else:
            return self._agent_text_rules(request, engine, state)

        result = self.apply_action(request.game_id, player_id, action)
        reply = result.narration
        if self.settings.llm_narrate:
            try:
                candidate = self.llm.narrate(
                    NARRATION_SYSTEM, self._narration_prompt(result)
                )[:500]
                if self._narration_is_safe(candidate, result):
                    reply = candidate
                else:
                    logger.warning(
                        "LLM narration rejected by safety check: %s",
                        candidate,
                    )
            except Exception as exc:  # noqa: BLE001 - narration fallback
                logger.warning("LLM narration failed: %s", exc)
        return AgentResponse(
            game_id=request.game_id,
            reply=reply,
            state=result.state,
        )

