import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import madam_client  # noqa: E402


def _frame(amplitude: int) -> bytes:
    samples = madam_client.CAPTURE_RATE * madam_client.CAPTURE_CHANNELS // 50
    return struct.pack("<h", amplitude) * samples


def test_goodbye_detection_is_explicit():
    assert madam_client.is_goodbye("Goodbye!")
    assert madam_client.is_goodbye("tot ziens")
    assert madam_client.is_goodbye("Doei.")
    assert not madam_client.is_goodbye("stop")
    assert not madam_client.is_goodbye("ik zeg goodbye")


def test_create_and_end_session_use_server_api(monkeypatch):
    calls = []

    class Response:
        status_code = 200

        def json(self):
            return {"id": "server-session"}

    def fake_post(url, **kwargs):
        calls.append((url, kwargs))
        return Response()

    monkeypatch.setattr(madam_client.requests, "post", fake_post)
    session_id = madam_client.create_assistant_session(
        "http://example", "token", "p1"
    )
    assert session_id == "server-session"
    assert calls[0][0].endswith("/v1/assistant/sessions")
    assert calls[0][1]["headers"]["Authorization"] == "Bearer token"

    assert madam_client.end_assistant_session(
        "http://example", "token", "server-session"
    )
    assert calls[1][0].endswith(
        "/v1/assistant/sessions/server-session/end"
    )
    assert calls[1][1]["json"] == {"reason": "client fallback"}

    vad = madam_client.EnergyVAD(min_speech_ms=240, end_silence_ms=700)
    vad.vad = None
    utterance = None
    for _ in range(50):
        utterance = vad.feed(_frame(0)) or utterance
    for _ in range(25):
        utterance = vad.feed(_frame(4000)) or utterance
    for _ in range(50):
        utterance = vad.feed(_frame(0)) or utterance
    assert utterance is not None
    assert len(utterance) >= 20 * vad.frame_bytes

    quiet = madam_client.EnergyVAD(min_speech_ms=240, end_silence_ms=700)
    quiet.vad = None
    for _ in range(100):
        assert quiet.feed(_frame(100)) is None
