from app.service import normalized_command


def create_game(client, headers):
    response = client.post(
        "/v1/games",
        headers=headers,
        json={
            "game_type": "word_game",
            "subject": "dieren",
            "players": ["A", "B"],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["game_id"]


def test_command_aliases_are_narrow():
    assert normalized_command("Pa?") == "pas"
    assert normalized_command("stoppen.") == "stop"
    assert normalized_command("eindigen") == "stop"
    assert normalized_command("aap") == "aap"


def test_pa_alias_passes_instead_of_submitting_a_word(client, headers):
    game_id = create_game(client, headers)
    response = client.post(
        "/v1/agent",
        headers=headers,
        json={"text": "pa", "game_id": game_id, "player_id": "p1"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"]["current_player"] == "p2"
    assert "pas" in body["reply"].lower()


def test_ik_zeg_word_phrase_submits_a_word_not_end_game(client, headers):
    game_id = create_game(client, headers)
    response = client.post(
        "/v1/agent",
        headers=headers,
        json={"text": "Ik zeg aap.", "game_id": game_id, "player_id": "p1"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"]["status"] == "active"
    assert body["state"]["players"][0]["score"] == 3
    assert body["state"]["current_player"] == "p2"


def test_het_woord_is_word_phrase_submits_a_word(client, headers):
    game_id = create_game(client, headers)
    response = client.post(
        "/v1/agent",
        headers=headers,
        json={
            "text": "Het woord is aap.",
            "game_id": game_id,
            "player_id": "p1",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["state"]["players"][0]["score"] == 3


def test_stoppen_alias_ends_the_game(client, headers):
    game_id = create_game(client, headers)
    response = client.post(
        "/v1/agent",
        headers=headers,
        json={"text": "stoppen", "game_id": game_id, "player_id": "p1"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["state"]["status"] == "finished"
