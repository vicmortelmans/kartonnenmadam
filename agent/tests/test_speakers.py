import io
import wave

import numpy as np
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database, VoiceProfileRepository
from app.main import create_app
from app.speakers import SpeakerService


class FakeEmbedder:
    model_name = "fake-speaker"

    def __init__(self, vector):
        vector = np.asarray(vector, dtype=np.float32)
        self.vector = vector / np.linalg.norm(vector)

    def embed(self, audio):
        return self.vector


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
        db_path=str(tmp_path / "speaker-test.db"),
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


def make_client(tmp_path, embedder, settings=None):
    settings = settings or make_settings(tmp_path)
    repo = VoiceProfileRepository(Database(settings.db_path))
    service = SpeakerService(repo, settings, embedder)
    app = create_app(settings, speaker=service)
    return TestClient(app), {"Authorization": "Bearer test-token"}, settings


def enroll(client, headers, consent=True, data=None):
    return client.post(
        "/v1/speakers/enroll",
        headers=headers,
        files={"file": ("voice.wav", data or wav_bytes(), "audio/wav")},
        data={
            "player_id": "p1",
            "name": "Vic",
            "consent": "true" if consent else "false",
        },
    )


def test_enroll_identify_list_delete(tmp_path):
    client, headers, _settings = make_client(
        tmp_path, FakeEmbedder([1, 0, 0])
    )
    response = enroll(client, headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["player_id"] == "p1"
    assert body["name"] == "Vic"
    assert body["dimension"] == 3
    assert body["consent"] is True

    listing = client.get("/v1/speakers", headers=headers).json()
    assert listing["count"] == 1
    assert "embedding" not in listing["profiles"][0]

    identify = client.post(
        "/v1/speakers/identify",
        headers=headers,
        files={"file": ("voice.wav", wav_bytes(), "audio/wav")},
    )
    assert identify.status_code == 200, identify.text
    match = identify.json()
    assert match["matched"] is True
    assert match["player_id"] == "p1"
    assert match["score"] > 0.99

    deleted = client.delete("/v1/speakers/p1", headers=headers).json()
    assert deleted["deleted"] == 1
    assert client.get("/v1/speakers", headers=headers).json()["count"] == 0
    no_match = client.post(
        "/v1/speakers/identify",
        headers=headers,
        files={"file": ("voice.wav", wav_bytes(), "audio/wav")},
    ).json()
    assert no_match["matched"] is False


def test_enrollment_requires_consent(tmp_path):
    client, headers, _settings = make_client(
        tmp_path, FakeEmbedder([1, 0, 0])
    )
    response = enroll(client, headers, consent=False)
    assert response.status_code == 403
    assert client.get("/v1/speakers", headers=headers).json()["count"] == 0


def test_different_speaker_does_not_match(tmp_path):
    settings = make_settings(tmp_path)
    client_a, headers, _settings = make_client(
        tmp_path, FakeEmbedder([1, 0, 0]), settings
    )
    assert enroll(client_a, headers).status_code == 200

    client_b, headers_b, _settings = make_client(
        tmp_path, FakeEmbedder([0, 1, 0]), settings
    )
    response = client_b.post(
        "/v1/speakers/identify",
        headers=headers_b,
        files={"file": ("voice.wav", wav_bytes(), "audio/wav")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["matched"] is False
    assert body["player_id"] is None
    assert body["score"] < 0.80


def test_speaker_auth_and_bad_wav(tmp_path):
    client, headers, _settings = make_client(
        tmp_path, FakeEmbedder([1, 0, 0])
    )
    no_auth = client.post(
        "/v1/speakers/identify",
        files={"file": ("voice.wav", wav_bytes(), "audio/wav")},
    )
    assert no_auth.status_code == 401
    bad = enroll(client, headers, data=b"not a wav")
    assert bad.status_code == 400


def test_speaker_unavailable_without_model(tmp_path):
    settings = make_settings(tmp_path)
    client = TestClient(create_app(settings))
    headers = {"Authorization": "Bearer test-token"}
    response = client.post(
        "/v1/speakers/identify",
        headers=headers,
        files={"file": ("voice.wav", wav_bytes(), "audio/wav")},
    )
    assert response.status_code == 503
