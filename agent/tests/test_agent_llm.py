from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.providers.llm import LLMError, ToolCall


class FakeLLM:
    def __init__(self, decision=None, narration="LLM-narratie.", error=None):
        self.decision = decision
        self.narration_text = narration
        self.error = error
        self.decide_calls = 0
        self.narrate_calls = 0

    def decide(self, system, user, tools):
        self.decide_calls += 1
        if self.error:
            raise self.error
        return self.decision

    def narrate(self, system, user):
        self.narrate_calls += 1
        if self.error:
            raise self.error
        return self.narration_text


def make_settings(tmp_path, narrate=True):
    return Settings(
        db_path=str(tmp_path / "llm-test.db"),
        device_token="test-token",
        host="127.0.0.1",
        port=8787,
        log_level="WARNING",
        llm_base_url="https://api.groq.com/openai/v1",
        llm_model="openai/gpt-oss-20b",
        llm_model_quality="openai/gpt-oss-120b",
        stt_model="whisper-large-v3-turbo",
        tts_provider="google",
        speaker_model_path=str(tmp_path / "no-speaker-model.onnx"),
        llm_api_key="fake-key",
        llm_timeout=5,
        llm_temperature=0.2,
        llm_max_tokens=100,
        llm_narrate=narrate,
        llm_quality=False,
    )


def make_client(tmp_path, fake, narrate=True):
    app = create_app(make_settings(tmp_path, narrate=narrate), llm=fake)
    return TestClient(app), {"Authorization": "Bearer test-token"}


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


def test_llm_tool_call_submits_word(tmp_path):
    fake = FakeLLM(
        decision=ToolCall("submit_word", {"word": "aap"}),
        narration="Goed, aap. B is nu aan de beurt met de letter p.",
    )
    client, headers = make_client(tmp_path, fake)
    game_id = create_game(client, headers)
    response = client.post(
        "/v1/agent",
        headers=headers,
        json={"text": "Ik noem aap", "game_id": game_id, "player_id": "p1"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["reply"] == "Goed, aap. B is nu aan de beurt met de letter p."
    assert body["state"]["players"][0]["score"] == 3
    assert body["state"]["current_player"] == "p2"
    assert fake.decide_calls == 1
    assert fake.narrate_calls == 1


def test_unsafe_llm_narration_falls_back(tmp_path):
    fake = FakeLLM(
        decision=ToolCall("pass_turn", {}),
        narration="Emma heeft het woord goed gekozen.",
    )
    client, headers = make_client(tmp_path, fake)
    game_id = create_game(client, headers)
    response = client.post(
        "/v1/agent",
        headers=headers,
        json={"text": "Ik pas", "game_id": game_id, "player_id": "p1"},
    )
    assert response.status_code == 200
    body = response.json()
    assert "past" in body["reply"]
    assert "goed gekozen" not in body["reply"]
    assert body["state"]["current_player"] == "p2"



def test_llm_status_does_not_change_state(tmp_path):
    fake = FakeLLM(decision=ToolCall("get_status", {}))
    client, headers = make_client(tmp_path, fake)
    game_id = create_game(client, headers)
    response = client.post(
        "/v1/agent",
        headers=headers,
        json={"text": "Wat is de stand?", "game_id": game_id},
    )
    assert response.status_code == 200
    body = response.json()
    assert "aan de beurt" in body["reply"]
    assert body["state"]["players"][0]["score"] == 0
    assert fake.narrate_calls == 0


def test_llm_error_falls_back_to_rules(tmp_path):
    fake = FakeLLM(error=LLMError("provider down"))
    client, headers = make_client(tmp_path, fake)
    game_id = create_game(client, headers)
    response = client.post(
        "/v1/agent",
        headers=headers,
        json={"text": "Ik zeg aap", "game_id": game_id, "player_id": "p1"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["state"]["players"][0]["score"] == 3
    assert "Goed" in body["reply"]


def test_llm_no_tool_falls_back_to_rules(tmp_path):
    fake = FakeLLM(decision=None)
    client, headers = make_client(tmp_path, fake)
    game_id = create_game(client, headers)
    response = client.post(
        "/v1/agent",
        headers=headers,
        json={"text": "Ik zeg aap", "game_id": game_id, "player_id": "p1"},
    )
    assert response.status_code == 200
    assert response.json()["state"]["players"][0]["score"] == 3


def test_simple_stop_bypasses_llm(tmp_path):
    fake = FakeLLM(decision=ToolCall("pass_turn", {}))
    client, headers = make_client(tmp_path, fake)
    game_id = create_game(client, headers)
    response = client.post(
        "/v1/agent",
        headers=headers,
        json={"text": "stop", "game_id": game_id, "player_id": "p1"},
    )
    assert response.status_code == 200
    assert response.json()["state"]["status"] == "finished"
    assert fake.decide_calls == 0


def test_single_word_bypasses_llm(tmp_path):
    fake = FakeLLM(decision=None)
    client, headers = make_client(tmp_path, fake)
    game_id = create_game(client, headers)
    response = client.post(
        "/v1/agent",
        headers=headers,
        json={"text": "aap", "game_id": game_id, "player_id": "p1"},
    )
    assert response.status_code == 200
    assert response.json()["state"]["players"][0]["score"] == 3
    assert fake.decide_calls == 0



def test_llm_narration_failure_uses_engine_narration(tmp_path):
    fake = FakeLLM(
        decision=ToolCall("submit_word", {"word": "aap"}),
        error=None,
    )

    def broken_narration(system, user):
        fake.narrate_calls += 1
        raise LLMError("narration down")

    fake.narrate = broken_narration
    client, headers = make_client(tmp_path, fake)
    game_id = create_game(client, headers)
    response = client.post(
        "/v1/agent",
        headers=headers,
        json={"text": "Ik zeg aap", "game_id": game_id, "player_id": "p1"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["state"]["players"][0]["score"] == 3
    assert "Goed, aap" in body["reply"]
