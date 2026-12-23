import io
import wave

import numpy as np

from app.providers.google_stt import GoogleSTT


def stereo_wav(rate=48000, seconds=0.2, invert_right=False):
    samples = np.zeros((int(rate * seconds), 2), dtype="<i2")
    samples[:, 0] = 1000
    samples[:, 1] = -1000 if invert_right else 1000
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(samples.tobytes())
    return buffer.getvalue()


def test_google_prepare_does_not_cancel_out_of_phase_channels():
    obj = object.__new__(GoogleSTT)
    obj.min_seconds = 1.6
    content, rate = obj._prepare(stereo_wav(invert_right=True))
    with wave.open(io.BytesIO(content), "rb") as handle:
        samples = np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2")
    assert int(np.max(np.abs(samples))) == 1000


def test_google_prepare_downmixes_and_pads():
    obj = object.__new__(GoogleSTT)
    obj.min_seconds = 1.6
    content, rate = obj._prepare(stereo_wav())
    with wave.open(io.BytesIO(content), "rb") as handle:
        assert handle.getnchannels() == 1
        assert handle.getsampwidth() == 2
        assert handle.getframerate() == rate
        assert handle.getnframes() >= int(1.6 * rate)


class _FakeConfig:
    class AudioEncoding:
        LINEAR16 = "LINEAR16"

    def __init__(self, **kwargs):
        self.kwargs = kwargs


class _FakeSpeech:
    RecognitionConfig = _FakeConfig

    class SpeechContext:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class RecognitionAudio:
        def __init__(self, **kwargs):
            self.kwargs = kwargs


class _FakeClient:
    def __init__(self):
        self.config = None

    def recognize(self, config, audio):
        self.config = config
        return type("Response", (), {"results": []})()


def test_google_transcribe_uses_command_and_search_model():
    obj = object.__new__(GoogleSTT)
    obj._speech = _FakeSpeech
    obj._client = _FakeClient()
    obj.language = "nl-BE"
    obj.prompt = "status, pas, stop"
    obj.model = "command_and_search"
    obj.min_seconds = 1.6

    assert obj.transcribe(stereo_wav(), "nl-BE") == ""
    assert obj._client.config.kwargs["model"] == "command_and_search"
