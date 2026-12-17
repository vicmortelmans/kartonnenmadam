import io
import wave
from dataclasses import replace
from urllib.parse import unquote

from fastapi.testclient import TestClient

from app.main import create_app


class FakeChatLLM:
    def __init__(self):
        self.chat_calls = 0
        self.histories = []

    def chat(self, system, user, history=None):
        self.chat_calls += 1
        self.histories.append(list(history or []))
        return f"Antwoord op: {user}"

    def decide(self, system, user, tools):
        return None

    def narrate(self, system, user):
        return "Narratie."


class FakeSTT:
    def transcribe(self, audio, language):
        return "Hoe laat is het?"


class FakeTTS:
    def synthesize(self, text):
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(24000)
            handle.writeframes(b"\x00\x00" * 2400)
        return buffer.getvalue()


def wav_bytes():
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * 3200)
    return buffer.getvalue()


def make_client(settings, llm, stt=None, tts=None):
    app = create_app(
        replace(settings, llm_api_key="fake-key", llm_narrate=False),
        llm=llm,
        stt=stt,
        tts=tts,
    )
    return TestClient(app), {"Authorization": "Bearer test-token"}


def test_assistant_help_and_time_are_deterministic(settings):
    fake = FakeChatLLM()
    client, headers = make_client(settings, fake)
    help_response = client.post(
        "/v1/assistant", headers=headers, json={"text": "help"}
    )
    assert help_response.status_code == 200, help_response.text
    assert help_response.json()["tool"] == "tool:help"
    assert "tijd" in help_response.json()["reply"]

    time_response = client.post(
        "/v1/assistant", headers=headers, json={"text": "Hoe laat is het?"}
    )
    assert time_response.status_code == 200
    assert time_response.json()["tool"] == "tool:time"
    assert "Het is" in time_response.json()["reply"]
    assert fake.chat_calls == 0


def test_assistant_general_question_uses_llm_and_keeps_session(settings):
    fake = FakeChatLLM()
    client, headers = make_client(settings, fake)
    first = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": "Wat is een capibara?"},
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["reply"] == "Antwoord op: Wat is een capibara?"
    assert body["session_id"]
    second = client.post(
        "/v1/assistant",
        headers=headers,
        json={"text": "En waar woont die?", "session_id": body["session_id"]},
    )
    assert second.status_code == 200
    assert second.json()["session_id"] == body["session_id"]
    assert fake.chat_calls == 2
    assert fake.histories[1]
    assert fake.histories[1][-1]["role"] == "assistant"


def test_assistant_audio_turn_uses_stt_tts(settings):
    fake = FakeChatLLM()
    client, headers = make_client(
        settings, fake, stt=FakeSTT(), tts=FakeTTS()
    )
    response = client.post(
        "/v1/assistant/turn",
        headers=headers,
        files={"file": ("turn.wav", wav_bytes(), "audio/wav")},
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("audio/wav")
    assert response.headers["x-madam-session-id"]
    assert response.headers["x-madam-transcript"] == "Hoe%20laat%20is%20het%3F"
    assert "Het is" in unquote(response.headers["x-madam-reply"])
    assert fake.chat_calls == 0
