"""Game engine registry."""
from __future__ import annotations

from app.game.base import GameEngine
from app.game.word_game import WordGameEngine


_ENGINES: dict[str, GameEngine] = {
    "word_game": WordGameEngine(),
}


def get_engine(game_type: str) -> GameEngine:
    try:
        return _ENGINES[game_type]
    except KeyError:
        raise ValueError(f"unknown game_type: {game_type}") from None
