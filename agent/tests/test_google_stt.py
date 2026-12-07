import io
import wave

import numpy as np

from app.providers.google_stt import GoogleSTT


def stereo_wav(rate=48000, seconds=0.2):
    samples = np.zeros((int(rate * seconds), 2), dtype="<i2")
    samples[:, 0] = 1000
    samples[:, 1] = 1000
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(samples.tobytes())
    return buffer.getvalue()


def test_google_prepare_downmixes_and_pads():
    obj = object.__new__(GoogleSTT)
    obj.min_seconds = 1.6
    content, rate = obj._prepare(stereo_wav())
    with wave.open(io.BytesIO(content), "rb") as handle:
        assert handle.getnchannels() == 1
        assert handle.getsampwidth() == 2
        assert handle.getframerate() == rate
        assert handle.getnframes() >= int(1.6 * rate)
