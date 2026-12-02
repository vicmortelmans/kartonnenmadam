"""Game engine interfaces.

A game engine owns the deterministic rules and state.  It must never depend on
an LLM to decide whether an action is legal or to change a score.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass
class ActionResult:
    accepted: bool
    reason: str | None
    score_delta: int
    state: dict[str, Any]
    narration: str


class GameEngine(Protocol):
    game_type: str
    rules_version: str

    def initial_state(
        self,
        *,
        players: list[str],
        subject: str,
        language: str,
        max_turns: int | None,
    ) -> dict[str, Any]:
        ...

    def apply(
        self,
        state: dict[str, Any],
        player_id: str,
        action: dict[str, Any],
    ) -> ActionResult:
        ...

    def public_state(self, state: dict[str, Any]) -> dict[str, Any]:
        ...

    def start_narration(self, state: dict[str, Any]) -> str:
        ...

    def status_narration(self, state: dict[str, Any]) -> str:
        ...
