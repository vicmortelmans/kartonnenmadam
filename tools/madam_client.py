#!/usr/bin/env python3
"""Kartonnen Madam tap-to-talk conversation client (runs ON the Raspberry Pi).

A short press starts one server-owned conversation session.  The client captures
continuously, uses WebRTC/energy VAD to find complete utterances, and sends each
utterance to the general assistant.  TTS playback pauses capture to avoid
hearing the HAT speaker.  The agent decides when the user wants to end the
conversation and calls its session tool; the server then sends a structured
session-ended signal back with the final turn.  A local goodbye phrase remains
as a safety fallback.

While Cline is still running, new speech is sent through the existing
``/v1/assistant/steer/turn`` path instead of starting a competing turn.  The
arcade LED stays on while the session is listening.  Pressing the button while
the agent is not speaking deliberately does nothing; this prevents accidental
session cancellation.  Pressing it during playback interrupts playback.

Game mode has been retired: games are now normal assistant requests handled by
the agent.

Examples
--------
  export MADAM_BASE_URL=http://192.168.68.131:8787
  export MADAM_DEVICE_TOKEN=...
  ./madam_client.py                     # tap-to-start conversation session
  ./madam_client.py --new-session       # force a new server session
  ./madam_client.py --text "help"       # text-only agent call
  ./madam_client.py --file /tmp/status.wav   # one WAV turn, no button
"""
from __future__ import annotations

import argparse
try:
    import audioop
except ImportError:  # Python 3.13 removed audioop; use the small fallback below.
    audioop = None
try:
    import webrtcvad
except ImportError:  # optional; energy VAD remains the fallback
    webrtcvad = None
import io
import json
import os
import re
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import wave
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

import requests

CAPTURE_RATE = 48000
CAPTURE_CHANNELS = 2
CAPTURE_WIDTH = 2
VAD_FRAME_SECONDS = 0.02

GOODBYE_PHRASES = {
    "goodbye",
    "good bye",
    "good by",
    "bye",
    "dag",
    "doei",
    "tot ziens",
    "tot zien",
    "totziens",
    "tot weerziens",
    "tot straks",
    "vaarwel",
    "einde",
}


def _load_env_file() -> None:
    """Load the Pi client env file without overriding shell variables."""
    path = Path(
        os.environ.get("MADAM_ENV_FILE", "/home/vic/km/madam.env")
    )
    if not path.is_file():
        return
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_env_file()

DEFAULT_BASE_URL = "http://192.168.68.131:8787"
DEFAULT_MIC = "plughw:CARD=seeed2micvoicec"
DEFAULT_OUT = "plughw:CARD=seeed2micvoicec"
DEFAULT_BUTTON_PIN = 17
STATE_DIR = Path(
    os.environ.get("MADAM_STATE_DIR", Path.home() / ".local/state/madam")
)
STATE_FILE = STATE_DIR / "game.json"


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2))
    STATE_FILE.chmod(0o600)


def api_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _led_on_level(args) -> int:
    return 0 if args.led_active_low else 1


def _led_off_level(args) -> int:
    return 1 if args.led_active_low else 0


def _setup_led(GPIO, args):
    if args.led_pin:
        GPIO.setup(args.led_pin, GPIO.OUT)
        GPIO.output(args.led_pin, _led_off_level(args))


def _led_on(GPIO, args):
    if args.led_pin:
        GPIO.output(args.led_pin, _led_on_level(args))


def _led_off(GPIO, args):
    if args.led_pin:
        GPIO.output(args.led_pin, _led_off_level(args))


def error_detail(response: requests.Response) -> str:
    try:
        return str(response.json().get("detail", response.text[:300]))
    except (ValueError, AttributeError):
        return response.text[:300]


def is_goodbye(text: str) -> bool:
    """Return True for an explicit spoken session-ending phrase."""
    clean = re.sub(r"[^\w\s]", "", text.lower()).strip()
    clean = re.sub(r"\s+", " ", clean)
    return clean in GOODBYE_PHRASES


def wav_from_frames(frames: list[bytes], path: str) -> str:
    """Wrap raw 48 kHz stereo PCM frames in a WAV file for the agent."""
    with wave.open(path, "wb") as handle:
        handle.setnchannels(CAPTURE_CHANNELS)
        handle.setsampwidth(CAPTURE_WIDTH)
        handle.setframerate(CAPTURE_RATE)
        handle.writeframes(b"".join(frames))
    return path


class EnergyVAD:
    """Small local endpointing VAD for continuous conversation capture.

    This is deliberately dependency-free.  It tracks the room's noise floor,
    finds a sustained speech onset, keeps a pre-roll, and returns a complete
    utterance after a trailing silence.  The agent still performs the real STT;
    this only decides which audio to upload.
    """

    def __init__(
        self,
        *,
        min_speech_ms: int = 80,
        end_silence_ms: int = 700,
        pre_roll_ms: int = 300,
        max_utterance_seconds: float = 15.0,
    ):
        frame_ms = int(VAD_FRAME_SECONDS * 1000)
        self.frame_bytes = int(
            CAPTURE_RATE * CAPTURE_CHANNELS * CAPTURE_WIDTH * VAD_FRAME_SECONDS
        )
        self.min_speech_frames = max(1, min_speech_ms // frame_ms)
        self.end_silence_frames = max(1, end_silence_ms // frame_ms)
        self.max_frames = max(
            1, int(max_utterance_seconds / VAD_FRAME_SECONDS)
        )
        self.pre_roll = deque(maxlen=max(1, pre_roll_ms // frame_ms))
        self.calibration_frames = max(1, 1000 // frame_ms)
        self.calibration_values: list[tuple[int, int]] = []
        self.calibrated = False
        self.noise_floor = 100.0
        self.noise_peak = 100.0
        self.vad = webrtcvad.Vad(3) if webrtcvad is not None else None
        self.speech_run = 0
        self.silence_run = 0
        self.speaking = False
        self.frames: list[bytes] = []

    def reset(self) -> None:
        self.speech_run = 0
        self.silence_run = 0
        self.speaking = False
        self.frames = []
        self.pre_roll.clear()
        # Keep the learned room floor; a new session usually starts in the
        # same room, and recalibrating on every utterance would be surprising.
        self.calibrated = True
        self.calibration_values = []

    def _rms(self, frame: bytes) -> int:
        if audioop is not None:
            return int(audioop.rms(frame, CAPTURE_WIDTH))
        from array import array

        samples = array("h")
        samples.frombytes(frame)
        if sys.byteorder != "little":
            samples.byteswap()
        if not samples:
            return 0
        return int(
            (sum(int(sample) * int(sample) for sample in samples) / len(samples))
            ** 0.5
        )

    def _peak(self, frame: bytes) -> int:
        if audioop is not None:
            return int(audioop.max(frame, CAPTURE_WIDTH))
        from array import array

        samples = array("h")
        samples.frombytes(frame)
        if sys.byteorder != "little":
            samples.byteswap()
        return int(max((abs(int(sample)) for sample in samples), default=0))

    def _is_speech_frame(self, frame: bytes, rms: int, peak: int) -> bool:
        """Reject noise bursts before the real STT request.

        WebRTC VAD is optional.  The RMS/peak ratio is a cheap guard against
        the broadband startup/ambient transients that the energy detector
        otherwise mistakes for speech.
        """
        if peak <= 0 or (rms / peak) < 0.35:
            return False
        if self.vad is None:
            threshold = max(250, int(self.noise_floor * 2.5))
            peak_threshold = max(600, int(self.noise_peak * 1.5))
            return rms >= threshold or peak >= peak_threshold

        # Pick the stronger channel for VAD; the HAT can present the two
        # channels with opposite polarity, which makes an average unreliable.
        if audioop is not None:
            left = audioop.tomono(frame, CAPTURE_WIDTH, 1, 0)
            right = audioop.tomono(frame, CAPTURE_WIDTH, 0, 1)
            mono = (
                left
                if audioop.rms(left, CAPTURE_WIDTH)
                >= audioop.rms(right, CAPTURE_WIDTH)
                else right
            )
        else:
            mono = frame[:: CAPTURE_CHANNELS * CAPTURE_WIDTH]
        return bool(self.vad.is_speech(mono, CAPTURE_RATE))

    def feed(self, frame: bytes) -> bytes | None:
        rms = self._rms(frame)
        peak = self._peak(frame)

        if not self.calibrated:
            self.calibration_values.append((rms, peak))
            if len(self.calibration_values) < self.calibration_frames:
                return None
            # Use a low percentile of the startup window.  The first arecord
            # frames contain a decaying transient; a median/mean would keep it.
            ordered_rms = sorted(item[0] for item in self.calibration_values)
            ordered_peak = sorted(item[1] for item in self.calibration_values)
            floor_index = max(0, int(len(ordered_rms) * 0.30) - 1)
            self.noise_floor = max(80.0, float(ordered_rms[floor_index]))
            self.noise_peak = max(100.0, float(ordered_peak[floor_index]))
            self.calibrated = True
            self.calibration_values = []
            return None

        speech_frame = self._is_speech_frame(frame, rms, peak)

        if not self.speaking:
            self.pre_roll.append(frame)
            if speech_frame:
                self.speech_run += 1
            else:
                self.speech_run = 0
                # Learn the background level only while there is no speech.
                if rms < max(250, self.noise_floor * 3):
                    self.noise_floor = (self.noise_floor * 0.95) + (rms * 0.05)
                if peak < max(600, self.noise_peak * 2):
                    self.noise_peak = (self.noise_peak * 0.95) + (peak * 0.05)

            if self.speech_run >= self.min_speech_frames:
                self.speaking = True
                self.silence_run = 0
                self.frames = list(self.pre_roll)
                self.pre_roll.clear()
            return None

        self.frames.append(frame)
        if not speech_frame:
            self.silence_run += 1
        else:
            self.silence_run = 0

        if (
            self.silence_run >= self.end_silence_frames
            or len(self.frames) >= self.max_frames
        ):
            utterance = b"".join(self.frames)
            self.reset()
            return utterance
        return None

class ContinuousCapture:
    """Run arecord continuously and expose fixed-size raw PCM frames."""

    def __init__(self, device: str):
        self.frame_bytes = int(
            CAPTURE_RATE * CAPTURE_CHANNELS * CAPTURE_WIDTH * VAD_FRAME_SECONDS
        )
        self.process = subprocess.Popen(
            [
                "arecord", "-q", "-D", device,
                "-c", str(CAPTURE_CHANNELS),
                "-r", str(CAPTURE_RATE),
                "-f", "S16_LE", "-t", "raw",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )

    def read_frame(self) -> bytes:
        if self.process.stdout is None:
            raise RuntimeError("arecord has no stdout")
        chunks: list[bytes] = []
        remaining = self.frame_bytes
        while remaining:
            chunk = self.process.stdout.read(remaining)
            if not chunk:
                raise RuntimeError("arecord stopped unexpectedly")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def pause(self) -> None:
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGSTOP)

    def resume(self) -> None:
        if self.process.poll() is not None:
            raise RuntimeError("arecord stopped while playback was active")
        self.process.send_signal(signal.SIGCONT)
        if self.process.stdout is not None:
            # Discard frames buffered while the microphone was paused.
            while select.select([self.process.stdout], [], [], 0)[0]:
                if not self.process.stdout.read1(65536):
                    break

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGINT)
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)


def wait_for_session_start(args) -> bool:
    """Wait for a deliberate short press; ignore long holds."""
    import RPi.GPIO as GPIO  # noqa: N813

    GPIO.setmode(GPIO.BCM)
    GPIO.setwarnings(False)
    GPIO.setup(args.button_pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
    _setup_led(GPIO, args)
    print(
        f"Short-press the arcade button (GPIO{args.button_pin}) "
        "to start a conversation. Ctrl-C to stop."
    )
    try:
        while True:
            while GPIO.input(args.button_pin):
                time.sleep(0.02)
            pressed = time.monotonic()
            while not GPIO.input(args.button_pin):
                time.sleep(0.02)
            duration = time.monotonic() - pressed
            if duration <= 0.8:
                return True
            print("Long press ignored; use a short press to start.")
    finally:
        _led_off(GPIO, args)
        GPIO.cleanup(args.button_pin)


def set_session_led(args, on: bool) -> None:
    """Set the arcade LED after play_wav has cleaned up its GPIO pins."""
    if not args.led_pin:
        return
    import RPi.GPIO as GPIO  # noqa: N813

    GPIO.setmode(GPIO.BCM)
    GPIO.setwarnings(False)
    GPIO.setup(args.led_pin, GPIO.OUT)
    GPIO.output(
        args.led_pin, _led_on_level(args) if on else _led_off_level(args)
    )
    if not on:
        GPIO.cleanup(args.led_pin)








def record_fixed(path: str, seconds: float, args) -> float:
    print(f"Recording {seconds:.1f}s from {args.mic_device} … speak now")
    GPIO = None
    if args.led_pin:
        import RPi.GPIO as GPIO  # noqa: N813

        GPIO.setmode(GPIO.BCM)
        GPIO.setwarnings(False)
        _setup_led(GPIO, args)
        _led_on(GPIO, args)
    try:
        subprocess.run(
            [
                "arecord", "-q", "-D", args.mic_device,
                "-c", "2", "-r", "48000", "-f", "S16_LE", "-t", "wav",
                "-d", str(seconds), path,
            ],
            check=True,
        )
    finally:
        if GPIO is not None:
            _led_off(GPIO, args)
            GPIO.cleanup(args.led_pin)
    return seconds




def print_timings(response) -> None:
    values = [
        (label, response.headers.get(header))
        for header, label in (
            ("X-Madam-STT-Ms", "stt"),
            ("X-Madam-Agent-Ms", "agent"),
            ("X-Madam-TTS-Ms", "tts"),
        )
    ]
    values = [(label, value) for label, value in values if value]
    if values:
        print("timings (ms): " + ", ".join(f"{name}={value}" for name, value in values))


def play_wav(path: str, args) -> bool:
    if args.no_play:
        return False
    GPIO = None
    if args.led_pin or args.button_pin:
        import RPi.GPIO as GPIO  # noqa: N813

        GPIO.setmode(GPIO.BCM)
        GPIO.setwarnings(False)
        if args.led_pin:
            _setup_led(GPIO, args)
            _led_on(GPIO, args)
        if args.button_pin:
            GPIO.setup(args.button_pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
    interrupted = False
    try:
        if not args.button_pin:
            subprocess.run(
                ["aplay", "-q", "-D", args.out_device, path],
                check=False,
            )
            return False
        player = subprocess.Popen(
            ["aplay", "-q", "-D", args.out_device, path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        while player.poll() is None:
            if GPIO.input(args.button_pin) == 0:
                interrupted = True
                player.terminate()
                try:
                    player.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    player.kill()
                print("playback interrupted")
                break
            time.sleep(0.02)
        return interrupted
    finally:
        if GPIO is not None:
            if args.led_pin:
                _led_off(GPIO, args)
            pins = [pin for pin in (args.led_pin, args.button_pin) if pin]
            if pins:
                GPIO.cleanup(pins)






def resolve_session(base_url: str, args) -> str:
    if args.session_id:
        session_id = args.session_id
    elif args.new_session:
        session_id = ""
    else:
        session_id = str(load_state().get("session_id", ""))
    if args.session_id or args.new_session:
        state = load_state()
        state.update({"base_url": base_url, "session_id": session_id})
        save_state(state)
    return session_id


def session_is_active(base_url: str, token: str, session_id: str) -> bool:
    if not session_id:
        return False
    try:
        response = requests.get(
            f"{base_url}/v1/assistant/sessions/{session_id}",
            headers=api_headers(token),
            timeout=10,
        )
    except requests.RequestException:
        return False
    if response.status_code != 200:
        return False
    try:
        return str(response.json().get("session", {}).get("status")) == "active"
    except ValueError:
        return False


def create_assistant_session(
    base_url: str, token: str, player_id: str
) -> str | None:
    """Create a server-owned session at the start of a mic session."""
    try:
        response = requests.post(
            f"{base_url}/v1/assistant/sessions",
            headers={**api_headers(token), "Content-Type": "application/json"},
            json={"player_id": player_id},
            timeout=15,
        )
    except requests.RequestException as exc:
        print(f"session create failed: {exc}")
        return None
    if response.status_code != 200:
        print(
            f"session create failed ({response.status_code}): "
            f"{error_detail(response)}"
        )
        return None
    session_id = str(response.json().get("id", "")).strip()
    return session_id or None


def end_assistant_session(
    base_url: str, token: str, session_id: str, reason: str = "client fallback"
) -> bool:
    """Best-effort archive/close when the client ends a session itself."""
    if not session_id:
        return False
    try:
        response = requests.post(
            f"{base_url}/v1/assistant/sessions/{session_id}/end",
            headers={**api_headers(token), "Content-Type": "application/json"},
            json={"reason": reason},
            timeout=15,
        )
    except requests.RequestException as exc:
        print(f"session end failed: {exc}")
        return False
    if response.status_code != 200:
        print(
            f"session end failed ({response.status_code}): "
            f"{error_detail(response)}"
        )
        return False
    return True


def assistant_text(
    base_url: str, token: str, text: str, session_id: str, player_id: str
) -> None:
    response = requests.post(
        f"{base_url}/v1/assistant",
        headers={**api_headers(token), "Content-Type": "application/json"},
        json={"text": text, "session_id": session_id or None,
              "player_id": player_id},
        timeout=60,
    )
    if response.status_code != 200:
        print(
            f"assistant failed ({response.status_code}): "
            f"{error_detail(response)}"
        )
        return
    body = response.json()
    print(f"madam: {body['reply']}")
    for source in body.get("sources", []):
        title = source.get("title", "")
        url = source.get("url", "")
        print(f"source: {title} — {url}")
    if body.get("session_id"):
        state = load_state()
        state.update(
            {
                "base_url": base_url,
                "session_id": body["session_id"],
                "player_id": player_id,
            }
        )
        save_state(state)


@dataclass
class AssistantTurnOutcome:
    path: str
    transcript: str
    reply: str
    session_id: str
    session_ended: bool = False


@dataclass
class AssistantSteerOutcome:
    transcript: str
    session_ended: bool = False


def assistant_turn_fetch(
    base_url: str,
    token: str,
    audio_path: str,
    session_id: str,
    player_id: str,
    args,
) -> AssistantTurnOutcome | None:
    print(f"sending {audio_path} …")
    with open(audio_path, "rb") as handle:
        response = requests.post(
            f"{base_url}/v1/assistant/turn",
            headers=api_headers(token),
            files={"file": ("turn.wav", handle, "audio/wav")},
            data={"session_id": session_id or None, "player_id": player_id},
            timeout=120,
        )
    if response.status_code != 200:
        print(
            f"assistant turn failed ({response.status_code}): "
            f"{error_detail(response)}"
        )
        return None
    transcript = unquote(response.headers.get("X-Madam-Transcript", ""))
    reply = unquote(response.headers.get("X-Madam-Reply", ""))
    returned_session = response.headers.get("X-Madam-Session-Id", "")
    ended_header = response.headers.get("X-Madam-Session-Ended", "")
    session_ended = ended_header.strip().lower() == "true"
    cache = response.headers.get("X-Madam-TTS-Cache", "")
    print(f"heard: {transcript!r}")
    print(f"madam: {reply}")
    if cache:
        print(f"(TTS cache: {cache})")
    print_timings(response)
    if returned_session:
        state = load_state()
        state.update(
            {
                "base_url": base_url,
                "session_id": returned_session,
                "player_id": player_id,
            }
        )
        save_state(state)
    path = tempfile.NamedTemporaryFile(
        prefix="madam-reply-", suffix=".wav", delete=False
    ).name
    Path(path).write_bytes(response.content)
    print(f"reply audio: {path}")
    return AssistantTurnOutcome(
        path=path,
        transcript=transcript,
        reply=reply,
        session_id=returned_session or session_id,
        session_ended=session_ended,
    )


def assistant_turn(
    base_url: str,
    token: str,
    audio_path: str,
    session_id: str,
    player_id: str,
    args,
) -> None:
    outcome = assistant_turn_fetch(
        base_url, token, audio_path, session_id, player_id, args
    )
    if outcome:
        play_wav(outcome.path, args)


def assistant_steer_turn(
    base_url: str,
    token: str,
    audio_path: str,
    session_id: str,
    args,
) -> AssistantSteerOutcome | None:
    print(f"sending steer {audio_path} …")
    with open(audio_path, "rb") as handle:
        response = requests.post(
            f"{base_url}/v1/assistant/steer/turn",
            headers=api_headers(token),
            files={"file": ("turn.wav", handle, "audio/wav")},
            data={"session_id": session_id},
            timeout=60,
        )
    if response.status_code != 200:
        print(
            f"assistant steer failed ({response.status_code}): "
            f"{error_detail(response)}"
        )
        return None
    body = response.json()
    transcript = str(body.get("transcript", ""))
    print(f"steer heard: {transcript!r}")
    return AssistantSteerOutcome(
        transcript=transcript,
        session_ended=bool(body.get("session_ended")),
    )




def _write_utterance(path: str, frames: list[bytes]) -> str:
    return wav_from_frames(frames, path)


def _run_conversation_session(
    base_url: str,
    token: str,
    session_id: str,
    player_id: str,
    args,
) -> tuple[str, bool]:
    """Run one continuous listening session until the server ends it."""
    capture = ContinuousCapture(args.mic_device)
    vad = EnergyVAD(
        min_speech_ms=args.vad_min_speech_ms,
        end_silence_ms=args.vad_end_silence_ms,
    )
    done = threading.Event()
    outcome: list[AssistantTurnOutcome | None] = [None]
    request_active = False
    pending_goodbye = False
    listening = False
    print(
        "session started; calibrating room noise, please wait for the LED "
        "before speaking."
    )
    set_session_led(args, False)
    try:
        while True:
            if done.is_set():
                request_active = False
                value = outcome[0]
                outcome[0] = None
                done.clear()
                if value is not None:
                    capture.pause()
                    play_wav(value.path, args)
                    capture.resume()
                    vad.reset()
                    set_session_led(args, True)
                    listening = True
                    session_id = value.session_id or session_id
                    if value.session_ended or pending_goodbye or is_goodbye(
                        value.transcript
                    ):
                        if not value.session_ended:
                            end_assistant_session(
                                base_url, token, session_id, "client goodbye"
                            )
                        print("session ended by assistant." if value.session_ended
                              else "session ended by client fallback.")
                        return session_id, True
                continue

            frame = capture.read_frame()
            utterance = vad.feed(frame)
            if vad.calibrated and not listening:
                set_session_led(args, True)
                listening = True
                print("listening; speak naturally. The assistant will end the session when asked.")
            if utterance is None:
                continue

            utterance_path = tempfile.NamedTemporaryFile(
                prefix="madam-utterance-", suffix=".wav", delete=False
            ).name
            _write_utterance(utterance_path, [utterance])

            if request_active:
                # Cline is still working: keep the user's words in the same
                # run instead of starting a competing turn.
                steer = assistant_steer_turn(
                    base_url, token, utterance_path, session_id, args
                )
                if steer is not None:
                    if steer.session_ended or is_goodbye(steer.transcript):
                        pending_goodbye = True
                continue

            request_active = True

            def worker(path: str = utterance_path) -> None:
                try:
                    outcome[0] = assistant_turn_fetch(
                        base_url, token, path, session_id, player_id, args
                    )
                except Exception as exc:  # noqa: BLE001 - keep session alive
                    print(f"assistant request failed: {exc}")
                finally:
                    done.set()

            threading.Thread(target=worker, daemon=True).start()
    finally:
        capture.close()
        set_session_led(args, False)


def assistant_conversation_loop(
    base_url: str,
    token: str,
    session_id: str,
    player_id: str,
    args,
) -> int:
    """Start one server-owned tap-to-talk session at a time."""
    explicit_resume = session_id
    while True:
        try:
            if not wait_for_session_start(args):
                return 0
            session_id = explicit_resume or create_assistant_session(
                base_url, token, player_id
            )
            explicit_resume = ""
            if not session_id:
                # Preserve voice functionality if session creation is down;
                # the server will create this fallback ID on first turn.
                session_id = f"client-{uuid.uuid4().hex}"
            state = load_state()
            state.update(
                {
                    "base_url": base_url,
                    "session_id": session_id,
                    "player_id": player_id,
                }
            )
            save_state(state)
            session_id, ended = _run_conversation_session(
                base_url, token, session_id, player_id, args
            )
            if ended:
                state = load_state()
                state.pop("session_id", None)
                save_state(state)
            if args.once:
                return 0
        except KeyboardInterrupt:
            print("\nstopped")
            return 0
        except Exception as exc:  # noqa: BLE001 - keep the client service alive
            print(f"session failed: {exc}")
            time.sleep(0.5)
            if args.once:
                return 1




def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url", default=env("MADAM_BASE_URL", DEFAULT_BASE_URL)
    )
    parser.add_argument("--token", default=env("MADAM_DEVICE_TOKEN"))
    parser.add_argument(
        "--mode",
        choices=("assistant",),
        default="assistant",
        help="Conversation mode; game mode has been retired in favour of the agent.",
    )
    parser.add_argument("--session-id", default="")
    parser.add_argument("--new-session", action="store_true")
    parser.add_argument("--player-id", default=env("MADAM_PLAYER_ID", "p1"))
    parser.add_argument(
        "--mic-device", default=env("MADAM_MIC_DEVICE", DEFAULT_MIC)
    )
    parser.add_argument(
        "--out-device", default=env("MADAM_OUT_DEVICE", DEFAULT_OUT)
    )
    parser.add_argument(
        "--button-pin",
        type=int,
        default=int(env("MADAM_BUTTON_PIN", str(DEFAULT_BUTTON_PIN))),
    )
    parser.add_argument(
        "--led-pin",
        type=int,
        default=int(env("MADAM_LED_PIN", "0")),
    )
    parser.add_argument(
        "--led-active-low",
        action="store_true",
        default=env("MADAM_LED_ACTIVE_LOW", "0").lower()
        in {"1", "true", "yes", "on"},
    )
    parser.add_argument(
        "--vad-min-speech-ms",
        type=int,
        default=int(env("MADAM_VAD_MIN_SPEECH_MS", "80")),
    )
    parser.add_argument(
        "--vad-end-silence-ms",
        type=int,
        default=int(env("MADAM_VAD_END_SILENCE_MS", "700")),
    )
    parser.add_argument("--file", help="upload this WAV once instead of recording")
    parser.add_argument(
        "--record-seconds", type=float, help="fixed-length record once"
    )
    parser.add_argument("--text", help="send text once")
    parser.add_argument(
        "--once", action="store_true", help="one conversation session, then exit"
    )
    parser.add_argument("--no-play", action="store_true")
    args = parser.parse_args()

    if not args.token:
        print("MADAM_DEVICE_TOKEN (or --token) is required", file=sys.stderr)
        return 2
    base_url = args.base_url.rstrip("/")
    session_id = resolve_session(base_url, args)
    if not args.session_id and not session_is_active(
        base_url, args.token, session_id
    ):
        session_id = create_assistant_session(
            base_url, args.token, args.player_id
        ) or session_id
        state = load_state()
        state.update(
            {
                "base_url": base_url,
                "session_id": session_id,
                "player_id": args.player_id,
            }
        )
        save_state(state)
    if args.text:
        assistant_text(
            base_url, args.token, args.text, session_id, args.player_id
        )
        return 0
    if args.file:
        assistant_turn(
            base_url, args.token, args.file, session_id,
            args.player_id, args
        )
        return 0
    if args.record_seconds:
        path = tempfile.NamedTemporaryFile(
            prefix="madam-turn-", suffix=".wav", delete=False
        ).name
        record_fixed(path, args.record_seconds, args)
        assistant_turn(
            base_url, args.token, path, session_id,
            args.player_id, args
        )
        return 0
    return assistant_conversation_loop(
        base_url,
        args.token,
        args.session_id if args.session_id else "",
        args.player_id,
        args,
    )


if __name__ == "__main__":
    raise SystemExit(main())
