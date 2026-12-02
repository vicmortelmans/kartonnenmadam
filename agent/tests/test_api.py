def create_game(client, headers):
    response = client.post(
        "/v1/games",
        headers=headers,
        json={
            "game_type": "word_game",
            "subject": "dieren",
            "players": ["A", "B"],
            "language": "nl",
            "max_turns": 50,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_health_does_not_require_auth(client):
    response = client.get("/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["llm_model"] == "openai/gpt-oss-20b"
    assert body["auth_enabled"] is True


def test_create_requires_auth(client):
    response = client.post(
        "/v1/games",
        json={"players": ["A"]},
    )
    assert response.status_code == 401


def test_create_game_and_actions(client, headers):
    game = create_game(client, headers)
    game_id = game["game_id"]
    assert game["state"]["current_player"] == "p1"
    assert game["state"]["required_letter"] is None

    response = client.post(
        f"/v1/games/{game_id}/actions",
        headers=headers,
        json={"player_id": "p1", "action": {"type": "submit_word", "word": "aap"}},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["accepted"] is True
    assert body["score_delta"] == 3
    assert body["state"]["current_player"] == "p2"
    assert body["state"]["required_letter"] == "p"

    response = client.get(f"/v1/games/{game_id}", headers=headers)
    assert response.status_code == 200
    assert response.json()["state"]["players"][0]["score"] == 3


def test_agent_text_loop(client, headers):
    game = create_game(client, headers)
    game_id = game["game_id"]

    response = client.post(
        "/v1/agent",
        headers=headers,
        json={"text": "aap", "game_id": game_id, "player_id": "p1"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "Goed" in body["reply"]
    assert body["state"]["current_player"] == "p2"

    response = client.post(
        "/v1/agent",
        headers=headers,
        json={"text": "status", "game_id": game_id},
    )
    assert response.status_code == 200
    assert "aan de beurt" in response.json()["reply"]

    response = client.post(
        "/v1/agent",
        headers=headers,
        json={"text": "stop", "game_id": game_id, "player_id": "p1"},
    )
    assert response.status_code == 200
    assert "Spel afgelopen" in response.json()["reply"]


def test_unknown_game_404(client, headers):
    response = client.get("/v1/games/does-not-exist", headers=headers)
    assert response.status_code == 404
