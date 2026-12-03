import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture
def settings(tmp_path):
    return Settings(
        db_path=str(tmp_path / "madam-test.db"),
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


@pytest.fixture
def client(settings):
    return TestClient(create_app(settings))


@pytest.fixture
def headers():
    return {"Authorization": "Bearer test-token"}
