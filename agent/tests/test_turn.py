import io
import wave
from urllib.parse import unquote

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.providers.stt import STTError
from app.providers.tts import TTSError


class FakeSTT:
    def __init__(self, text="aap", error=None):
        self.text = text
        self.error = error
        self.calls = []

    def transcribe(self, audio, language):
        self.calls.append((len(audio), language))
        if self.error:
            raise self.error
        return self.text


class FakeTTS:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def synthesize(self, text):
        self.calls.append(text)
        if self.error:
            raise self.error
        return wav_bytes(rate=24000, seconds=0.1)


class BrokenTTS:
    def synthesize(self, text):
        raise TTSError("provider down")


def wav_bytes(rate=16000, seconds=0.5):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(rate * seconds))
    return buffer.getvalue()


def make_settings(tmp_path):
    return Settings(
        db_path=str(tmp_path / "turn-test.db"),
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
    )


def make_client(tmp_path, stt=None, tts=None):
    app = create_app(make_settings(tmp_path), stt=stt, tts=tts)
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


def post_turn(client, headers, game_id=None, player_id="p1", data=None):
    form = {}
    if game_id:
        form["game_id"] = game_id
    if player_id:
        form["player_id"] = player_id
    return client.post(
        "/v1/turn",
        headers=headers,
        files={"file": ("turn.wav", data or wav_bytes(), "audio/wav")},
        data=form,
    )


def test_turn_audio_in_audio_out(tmp_path):
    stt = FakeSTT("aap")
    tts = FakeTTS()
    client, headers = make_client(tmp_path, stt, tts)
    game_id = create_game(client, headers)

    response = post_turn(client, headers, game_id)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("audio/wav")
    assert response.content[:4] == b"RIFF"
    assert unquote(response.headers["x-madam-transcript"]) == "aap"
    assert "Goed" in unquote(response.headers["x-madam-reply"])
    assert response.headers["x-madam-tts-cache"] == "miss"
    assert len(tts.calls) == 1
    assert stt.calls and stt.calls[0][1] == "nl"

    game = client.get(f"/v1/games/{game_id}", headers=headers).json()
    assert game["state"]["players"][0]["score"] == 3
    assert game["state"]["current_player"] == "p2"


def test_turn_tts_cache_hit(tmp_path):
    stt = FakeSTT("status")
    tts = FakeTTS()
    client, headers = make_client(tmp_path, stt, tts)
    game_id = create_game(client, headers)

    first = post_turn(client, headers, game_id)
    second = post_turn(client, headers, game_id)
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert len(tts.calls) == 1
    assert first.headers["x-madam-tts-cache"] == "miss"
    assert second.headers["x-madam-tts-cache"] == "hit"
    assert len(list((tmp_path / "tts").glob("*.wav"))) == 1


def test_turn_rejects_bad_wav(tmp_path):
    stt = FakeSTT("aap")
    client, headers = make_client(tmp_path, stt, FakeTTS())
    response = post_turn(client, headers, data=b"not a wav file")
    assert response.status_code == 400
    assert stt.calls == []


def test_turn_requires_auth(tmp_path):
    client, _headers = make_client(tmp_path, FakeSTT(), FakeTTS())
    response = client.post(
        "/v1/turn",
        files={"file": ("turn.wav", wav_bytes(), "audio/wav")},
    )
    assert response.status_code == 401


def test_turn_without_providers_is_unavailable(tmp_path):
    client, headers = make_client(tmp_path)
    response = post_turn(client, headers)
    assert response.status_code == 503


def test_turn_empty_transcript_is_422(tmp_path):
    client, headers = make_client(tmp_path, FakeSTT(""), FakeTTS())
    response = post_turn(client, headers)
    assert response.status_code == 422


def test_turn_tts_failure_is_502(tmp_path):
    client, headers = make_client(tmp_path, FakeSTT("aap"), BrokenTTS())
    game_id = create_game(client, headers)
    response = post_turn(client, headers, game_id)
    assert response.status_code == 502


def test_turn_stt_failure_is_502(tmp_path):
    client, headers = make_client(
        tmp_path, FakeSTT(error=STTError("provider down")), FakeTTS()
    )
    response = post_turn(client, headers)
    assert response.status_code == 502
