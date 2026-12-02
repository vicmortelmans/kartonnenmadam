"""Last-letter word game.

Players agree on a subject (for example ``dieren``).  The first player says a
word in that subject; each next word must start with the last letter of the
previous word and must not have been used before.  A word scores one point per
letter.  If the bundled word list has no unused candidate for a letter, the next
player may choose a fresh word; otherwise the required letter must be honoured.

The engine is deterministic and independent of any LLM.  A later milestone can
add an LLM narrator/referee on top, but legality and scores stay here.
"""
from __future__ import annotations

import copy
import json
import unicodedata
from pathlib import Path
from typing import Any

from app.game.base import ActionResult

AGENT_DIR = Path(__file__).resolve().parents[2]
RULES_PATH = AGENT_DIR / "rules" / "word_game.json"
BANK_PATH = AGENT_DIR / "app" / "data" / "word_banks.json"

DEFAULT_RULES: dict[str, Any] = {
    "version": "1",
    "default_subject": "dieren",
    "scoring": {"per_letter": 1},
    "min_word_length": 2,
    "max_word_length": 40,
}


def _load_json(path: Path, fallback: Any) -> Any:
    try:
        with path.open(encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return fallback


RULES: dict[str, Any] = {**DEFAULT_RULES, **_load_json(RULES_PATH, {})}
_raw_banks: dict[str, list[str]] = _load_json(BANK_PATH, {})
BANKS: dict[str, set[str]] = {
    subject.strip().lower(): {
        "".join(
            c
            for c in unicodedata.normalize("NFKD", word.strip().lower())
            if not unicodedata.combining(c)
        )
        for word in words
    }
    for subject, words in _raw_banks.items()
}


def normalize_word(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.strip().lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


class WordGameEngine:
    game_type = "word_game"
    rules_version = str(RULES.get("version", "1"))

    def _bank(self, state: dict[str, Any]) -> set[str] | None:
        return BANKS.get(str(state.get("subject", "")).strip().lower())

    def _per_letter(self) -> int:
        return int(RULES.get("scoring", {}).get("per_letter", 1))

    def initial_state(
        self,
        *,
        players: list[str],
        subject: str,
        language: str,
        max_turns: int | None,
    ) -> dict[str, Any]:
        names = [name.strip() for name in players if name.strip()]
        if not names:
            raise ValueError("at least one player is required")
        if len({name.lower() for name in names}) != len(names):
            raise ValueError("player names must be unique")
        subject = subject.strip() or str(RULES.get("default_subject", "dieren"))
        bank = BANKS.get(subject.lower())
        state: dict[str, Any] = {
            "game_type": self.game_type,
            "rules_version": self.rules_version,
            "subject": subject,
            "language": language,
            "players": [
                {"id": f"p{index + 1}", "name": name, "score": 0}
                for index, name in enumerate(names)
            ],
            "order": [f"p{index + 1}" for index in range(len(names))],
            "current_index": 0,
            "turn_number": 0,
            "max_turns": max_turns,
            "required_letter": None,
            "used_words": [],
            "history": [],
            "last_word": None,
            "last_player": None,
            "status": "active",
            "winner": None,
            "winners": [],
            "has_word_bank": bank is not None,
            "free_choice": False,
        }
        return state

    def _current_player(self, state: dict[str, Any]) -> str:
        return state["order"][state["current_index"]]

    def _player(self, state: dict[str, Any], player_id: str) -> dict[str, Any]:
        for player in state["players"]:
            if player["id"] == player_id:
                return player
        raise ValueError(f"unknown player: {player_id}")

    def _name(self, state: dict[str, Any], player_id: str) -> str:
        return self._player(state, player_id)["name"]

    def _required_phrase(self, state: dict[str, Any]) -> str:
        letter = state.get("required_letter")
        if letter:
            return f"een woord dat met de letter {letter} begint"
        return f"een woord over {state['subject']}"

    def _score_summary(self, state: dict[str, Any]) -> str:
        return ", ".join(
            f"{player['name']} {player['score']}" for player in state["players"]
        )

    def _finish(self, state: dict[str, Any]) -> None:
        best = max(player["score"] for player in state["players"])
        winners = [
            player["id"] for player in state["players"] if player["score"] == best
        ]
        state["status"] = "finished"
        state["winners"] = winners
        state["winner"] = winners[0] if len(winners) == 1 else None

    def _end_narration(self, state: dict[str, Any]) -> str:
        names = [self._name(state, player_id) for player_id in state["winners"]]
        if len(names) == 1:
            result = f"Winnaar: {names[0]}."
        else:
            result = "Gelijkspel: " + " en ".join(names) + "."
        return f"Spel afgelopen. Scores: {self._score_summary(state)}. {result}"

    def _has_candidate(self, state: dict[str, Any], letter: str) -> bool:
        bank = self._bank(state)
        if bank is None:
            return True
        used = set(state["used_words"])
        return any(word not in used and word.startswith(letter) for word in bank)

    def _advance(self, state: dict[str, Any]) -> None:
        state["turn_number"] += 1
        state["current_index"] = (
            state["current_index"] + 1
        ) % len(state["order"])
        state["free_choice"] = False
        max_turns = state.get("max_turns")
        if max_turns is not None and state["turn_number"] >= max_turns:
            self._finish(state)
            return
        letter = state.get("required_letter")
        if letter and not self._has_candidate(state, letter):
            state["required_letter"] = None
            state["free_choice"] = True

    def _history_entry(
        self,
        state: dict[str, Any],
        player_id: str,
        action: str,
        accepted: bool,
        reason: str | None,
        word: str | None,
        score_delta: int,
    ) -> None:
        state["history"].append(
            {
                "turn": state["turn_number"] + (1 if accepted else 0),
                "player_id": player_id,
                "action": action,
                "word": word,
                "accepted": accepted,
                "reason": reason,
                "score_delta": score_delta,
            }
        )

    def _reject(self, state: dict[str, Any], player_id: str, reason: str) -> ActionResult:
        self._history_entry(
            state, player_id, "submit_word", False, reason, None, 0
        )
        narration = (
            f"Dat telt niet: {reason}. {self._name(state, player_id)} "
            f"probeert opnieuw met {self._required_phrase(state)}."
        )
        return ActionResult(False, reason, 0, state, narration)

    def apply(
        self,
        state: dict[str, Any],
        player_id: str,
        action: dict[str, Any],
    ) -> ActionResult:
        state = copy.deepcopy(state)
        if state.get("status") != "active":
            return ActionResult(
                False, "het spel is afgelopen", 0, state,
                self._end_narration(state),
            )
        action_type = str(action.get("type", "")).strip()
        current = self._current_player(state)

        if action_type == "submit_word":
            if player_id != current:
                return self._reject(
                    state, player_id,
                    f"{self._name(state, player_id)} is niet aan de beurt",
                )
            raw = str(action.get("word", ""))
            normalized, reason = self._validate(state, raw)
            if reason:
                return self._reject(state, player_id, reason)
            score = len(normalized) * self._per_letter()
            player = self._player(state, player_id)
            player["score"] += score
            state["used_words"].append(normalized)
            state["last_word"] = raw.strip()
            state["last_player"] = player_id
            state["required_letter"] = normalized[-1]
            self._history_entry(
                state, player_id, "submit_word", True, None, raw.strip(), score
            )
            self._advance(state)
            if state["status"] == "finished":
                narration = self._end_narration(state)
            else:
                next_player = self._name(state, self._current_player(state))
                if state.get("free_choice"):
                    narration = (
                        f"Goed, {raw.strip()} ({score} punten). Er zijn geen "
                        f"ongebruikte woorden meer met de letter "
                        f"{normalized[-1]}; {next_player} mag een nieuw woord kiezen."
                    )
                else:
                    narration = (
                        f"Goed, {raw.strip()} ({score} punten). "
                        f"{next_player} is aan de beurt met "
                        f"{self._required_phrase(state)}."
                    )
            state["current_player"] = self._current_player(state)
            return ActionResult(True, None, score, state, narration)

        if action_type == "pass":
            if player_id != current:
                return self._reject(
                    state, player_id,
                    f"{self._name(state, player_id)} is niet aan de beurt",
                )
            self._history_entry(state, player_id, "pass", True, "pas", None, 0)
            self._advance(state)
            if state["status"] == "finished":
                narration = self._end_narration(state)
            else:
                narration = (
                    f"{self._name(state, player_id)} past. "
                    f"{self._name(state, self._current_player(state))} is aan de "
                    f"beurt met {self._required_phrase(state)}."
                )
            state["current_player"] = self._current_player(state)
            return ActionResult(True, "pas", 0, state, narration)

        if action_type == "end_game":
            self._finish(state)
            return ActionResult(
                True, "einde", 0, state, self._end_narration(state)
            )

        return self._reject(
            state, player_id, f"onbekende actie: {action_type}"
        )

    def _validate(
        self, state: dict[str, Any], raw: str
    ) -> tuple[str, str | None]:
        text = raw.strip()
        normalized = normalize_word(text)
        if not text or not normalized:
            return normalized, "noem één woord"
        if not normalized.isalpha():
            return normalized, "gebruik alleen letters"
        minimum = int(RULES.get("min_word_length", 2))
        maximum = int(RULES.get("max_word_length", 40))
        if len(normalized) < minimum:
            return normalized, f"het woord moet minstens {minimum} letters hebben"
        if len(normalized) > maximum:
            return normalized, f"het woord mag hoogstens {maximum} letters hebben"
        required = state.get("required_letter")
        if required and normalized[0] != required:
            return normalized, (
                f"het woord moet met de letter {required} beginnen"
            )
        if normalized in state["used_words"]:
            return normalized, f"{text} is al gebruikt"
        bank = self._bank(state)
        if bank is not None and normalized not in bank:
            return normalized, (
                f"{text} staat niet in de woordenlijst voor "
                f"{state['subject']}"
            )
        return normalized, None

    def start_narration(self, state: dict[str, Any]) -> str:
        current = self._name(state, self._current_player(state))
        return (
            f"We spelen het laatste-letter-spel over {state['subject']}. "
            f"{current} begint. Noem {self._required_phrase(state)}."
        )

    def status_narration(self, state: dict[str, Any]) -> str:
        if state.get("status") != "active":
            return self._end_narration(state)
        current = self._name(state, self._current_player(state))
        if state.get("free_choice"):
            return (
                f"Er zijn geen ongebruikte woorden meer met de vorige letter; "
                f"{current} mag een nieuw woord over {state['subject']} kiezen. "
                f"Scores: {self._score_summary(state)}."
            )
        return (
            f"{current} is aan de beurt met {self._required_phrase(state)}. "
            f"Scores: {self._score_summary(state)}."
        )

    def public_state(self, state: dict[str, Any]) -> dict[str, Any]:
        view = copy.deepcopy(state)
        view["current_player"] = (
            self._current_player(state)
            if state.get("status") == "active"
            else None
        )
        view["scores"] = {
            player["name"]: player["score"] for player in view["players"]
        }
        view["history"] = view["history"][-20:]
        return view



