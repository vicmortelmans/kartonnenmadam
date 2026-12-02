#!/usr/bin/env python3
"""Smoke-test a running agent instance using only the standard library."""
from __future__ import annotations

import json
import os
import urllib.request

BASE = os.environ.get("MADAM_BASE", "http://127.0.0.1:8787")
TOKEN = os.environ.get("MADAM_TOKEN", "dev-token")


def request(method: str, path: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        BASE + path,
        data=data,
        method=method,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {TOKEN}",
        },
    )
    with urllib.request.urlopen(req, timeout=10) as response:
        return json.loads(response.read().decode())


def main() -> None:
    print("health:", request("GET", "/v1/health"))
    game = request(
        "POST",
        "/v1/games",
        {
            "game_type": "word_game",
            "subject": "dieren",
            "players": ["Vic", "Emma"],
            "max_turns": 20,
        },
    )
    game_id = game["game_id"]
    print("created:", game_id, game["narration"])

    result = request(
        "POST",
        f"/v1/games/{game_id}/actions",
        {"player_id": "p1", "action": {"type": "submit_word", "word": "aap"}},
    )
    print("aap:", result["accepted"], result["narration"])

    reply = request(
        "POST",
        "/v1/agent",
        {"text": "poes", "game_id": game_id, "player_id": "p2"},
    )
    print("poes:", reply["reply"])

    status = request(
        "POST", "/v1/agent", {"text": "status", "game_id": game_id}
    )
    print("status:", status["reply"])

    stop = request(
        "POST",
        "/v1/agent",
        {"text": "stop", "game_id": game_id, "player_id": "p1"},
    )
    print("stop:", stop["reply"])


if __name__ == "__main__":
    main()
