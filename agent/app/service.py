"""Application service: game lifecycle and the text-only agent loop."""
from __future__ import annotations

import uuid
from typing import Any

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


class GameNotFound(Exception):
    pass


HELP = (
    "Ik ben de Kartonnen Madam-agent. Maak een spel met POST /v1/games, "
    "stuur dan een woord, 'pas', 'status' of 'stop'. "
    "Voorbeeld: {\"text\":\"aap\",\"game_id\":\"...\",\"player_id\":\"p1\"}."
)


class GameService:
    def __init__(self, repo: GameRepository, settings: Settings):
        self.repo = repo
        self.settings = settings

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
        view = engine.public_state(state)
        player_id = request.player_id or view.get("current_player")
        text = request.text.strip()
        lowered = text.lower()

        if lowered in {"help", "?", "hulp"}:
            return AgentResponse(
                game_id=request.game_id, reply=HELP, state=view
            )
        if lowered in {"status", "score", "scores", "stand"}:
            return AgentResponse(
                game_id=request.game_id,
                reply=engine.status_narration(state),
                state=view,
            )
        if lowered in {"stop", "einde", "end", "klaar"}:
            result = self.apply_action(
                request.game_id, player_id, {"type": "end_game"}
            )
            return AgentResponse(
                game_id=request.game_id,
                reply=result.narration,
                state=result.state,
            )
        if lowered in {"pas", "pass"}:
            result = self.apply_action(
                request.game_id, player_id, {"type": "pass"}
            )
            return AgentResponse(
                game_id=request.game_id,
                reply=result.narration,
                state=result.state,
            )

        word = text
        for prefix in ("woord:", "zeg:", "ik zeg "):
            if lowered.startswith(prefix):
                word = text[len(prefix):].strip()
                break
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
