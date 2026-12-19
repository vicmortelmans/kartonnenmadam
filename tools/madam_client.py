#!/usr/bin/env python3
"""Kartonnen Madam push-to-talk client (runs ON the Raspberry Pi).

The HAT button (GPIO17) is held while speaking; on release the WAV is sent to
the agent's ``/v1/turn`` endpoint and the returned Dutch WAV is played through
the HAT JST speaker.  The game id is remembered in
``~/.local/state/madam/game.json`` (override with ``MADAM_STATE_DIR``).

In assistant mode, the client keeps the button monitor alive while a Cline
request is pending. Holding the button during that time records a steering clip
and sends it to ``/v1/assistant/steer/turn``; the original request continues.

Examples
--------
  export MADAM_BASE_URL=http://192.168.68.131:8787
  export MADAM_DEVICE_TOKEN=...
  ./madam_client.py --new-game --players Vic
  ./madam_client.py                     # game button loop
  ./madam_client.py --mode assistant    # general assistant button loop
  ./madam_client.py --mode assistant --text "help"
  ./madam_client.py --file /tmp/status.wav   # no button, test upload/playback
  ./madam_client.py --text status        # text-only agent call
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import unquote

import requests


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


def create_game(base_url: str, token: str, args) -> str:
    payload = {
        "game_type": "word_game",
        "subject": args.subject,
        "players": [p.strip() for p in args.players.split(",") if p.strip()],
        "max_turns": args.max_turns,
    }
    response = requests.post(
        f"{base_url}/v1/games",
        headers={**api_headers(token), "Content-Type": "application/json"},
        json=payload,
        timeout=30,
    )
    if response.status_code != 200:
        raise RuntimeError(
            f"game creation failed ({response.status_code}): "
            f"{error_detail(response)}"
        )
    body = response.json()
    print(f"Game {body['game_id']}: {body['narration']}")
    save_state(
        {
            "base_url": base_url,
            "game_id": body["game_id"],
            "player_id": args.player_id,
        }
    )
    return body["game_id"]


def resolve_game(base_url: str, token: str, args) -> str:
    if args.game_id:
        game_id = args.game_id
    elif args.new_game:
        game_id = create_game(base_url, token, args)
    else:
        state = load_state()
        game_id = state.get("game_id", "")
        if not game_id:
            raise RuntimeError(
                "no saved game; run with --new-game (or pass --game-id)"
            )
    if args.game_id or args.new_game:
        save_state(
            {
                "base_url": base_url,
                "game_id": game_id,
                "player_id": args.player_id,
            }
        )
    return game_id


def record_button(path: str, pin: int, args) -> float | None:
    import RPi.GPIO as GPIO

    GPIO.setmode(GPIO.BCM)
    GPIO.setwarnings(False)
    GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
    _setup_led(GPIO, args)
    print(f"Hold the arcade button (GPIO{pin}), speak, release. Ctrl-C to stop.")
    try:
        while GPIO.input(pin):
            time.sleep(0.02)
        started = time.monotonic()
        _led_on(GPIO, args)
        recorder = subprocess.Popen(
            [
                "arecord", "-q", "-D", args.mic_device,
                "-c", "2", "-r", "48000", "-f", "S16_LE", "-t", "wav", path,
            ]
        )
        print("recording …")
        while not GPIO.input(pin) and time.monotonic() - started < 28:
            time.sleep(0.02)
        time.sleep(0.15)
        recorder.send_signal(signal.SIGINT)
        try:
            recorder.wait(timeout=5)
        except subprocess.TimeoutExpired:
            recorder.kill()
        _led_off(GPIO, args)
        duration = time.monotonic() - started
        if duration < 0.35:
            print("too short; discarded")
            return None
        print(f"recorded {duration:.1f}s")
        return duration
    finally:
        _led_off(GPIO, args)
        GPIO.cleanup([pin, args.led_pin] if args.led_pin else pin)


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


def identify_speaker(base_url: str, token: str, path: str) -> str | None:
    with open(path, "rb") as handle:
        response = requests.post(
            f"{base_url}/v1/speakers/identify",
            headers=api_headers(token),
            files={"file": ("turn.wav", handle, "audio/wav")},
            timeout=60,
        )
    if response.status_code != 200:
        print(
            f"speaker ID unavailable ({response.status_code}); "
            "using configured player"
        )
        return None
    body = response.json()
    if body.get("matched"):
        print(
            f"speaker: {body.get('name')} ({body.get('player_id')}) "
            f"score {body.get('score'):.3f}"
        )
        return str(body["player_id"])
    score = body.get("score")
    if score is not None:
        print(f"speaker: no match (best {score:.3f}); using configured player")
    else:
        print("speaker: no match; using configured player")
    return None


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


def turn(
    base_url: str,
    token: str,
    audio_path: str,
    game_id: str,
    player_id: str,
    args,
) -> None:
    if args.identify:
        identified = identify_speaker(base_url, token, audio_path)
        if identified:
            player_id = identified
    print(f"sending {audio_path} …")
    with open(audio_path, "rb") as handle:
        response = requests.post(
            f"{base_url}/v1/turn",
            headers=api_headers(token),
            files={"file": ("turn.wav", handle, "audio/wav")},
            data={"game_id": game_id, "player_id": player_id},
            timeout=120,
        )
    if response.status_code != 200:
        print(f"turn failed ({response.status_code}): {error_detail(response)}")
        return
    transcript = unquote(response.headers.get("X-Madam-Transcript", ""))
    reply = unquote(response.headers.get("X-Madam-Reply", ""))
    returned_game = response.headers.get("X-Madam-Game-Id", "")
    cache = response.headers.get("X-Madam-TTS-Cache", "")
    print(f"heard: {transcript!r}")
    print(f"madam: {reply}")
    if cache:
        print(f"(TTS cache: {cache})")
    print_timings(response)
    if returned_game:
        save_state(
            {
                "base_url": base_url,
                "game_id": returned_game,
                "player_id": player_id,
            }
        )
    path = tempfile.NamedTemporaryFile(
        prefix="madam-reply-", suffix=".wav", delete=False
    ).name
    Path(path).write_bytes(response.content)
    print(f"reply audio: {path}")
    play_wav(path, args)


def text_mode(
    base_url: str, token: str, text: str, game_id: str, player_id: str
) -> None:
    response = requests.post(
        f"{base_url}/v1/agent",
        headers={**api_headers(token), "Content-Type": "application/json"},
        json={"text": text, "game_id": game_id, "player_id": player_id},
        timeout=60,
    )
    if response.status_code != 200:
        print(f"agent failed ({response.status_code}): {error_detail(response)}")
        return
    body = response.json()
    print(f"madam: {body['reply']}")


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


def assistant_turn_fetch(
    base_url: str,
    token: str,
    audio_path: str,
    session_id: str,
    player_id: str,
    args,
) -> str | None:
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
    return path


def assistant_turn(
    base_url: str,
    token: str,
    audio_path: str,
    session_id: str,
    player_id: str,
    args,
) -> None:
    path = assistant_turn_fetch(
        base_url, token, audio_path, session_id, player_id, args
    )
    if path:
        play_wav(path, args)


def assistant_steer_turn(
    base_url: str,
    token: str,
    audio_path: str,
    session_id: str,
    args,
) -> bool:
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
        return False
    body = response.json()
    print(f"steer heard: {body.get('transcript', '')!r}")
    return True


def record_button_until(
    path: str,
    pin: int,
    args,
    done: threading.Event,
) -> float | None:
    """Record a steering clip unless the original request finishes first."""
    import RPi.GPIO as GPIO

    GPIO.setmode(GPIO.BCM)
    GPIO.setwarnings(False)
    GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
    _setup_led(GPIO, args)
    try:
        while GPIO.input(pin) and not done.is_set():
            time.sleep(0.02)
        if done.is_set():
            return None
        started = time.monotonic()
        _led_on(GPIO, args)
        recorder = subprocess.Popen(
            [
                "arecord", "-q", "-D", args.mic_device,
                "-c", "2", "-r", "48000", "-f", "S16_LE", "-t", "wav", path,
            ]
        )
        print("recording steer …")
        while (
            not GPIO.input(pin)
            and not done.is_set()
            and time.monotonic() - started < 28
        ):
            time.sleep(0.02)
        time.sleep(0.15)
        recorder.send_signal(signal.SIGINT)
        try:
            recorder.wait(timeout=5)
        except subprocess.TimeoutExpired:
            recorder.kill()
        _led_off(GPIO, args)
        duration = time.monotonic() - started
        if duration < 0.35:
            print("steer too short; discarded")
            return None
        print(f"recorded steer {duration:.1f}s")
        return duration
    finally:
        _led_off(GPIO, args)
        GPIO.cleanup([pin, args.led_pin] if args.led_pin else pin)


def assistant_button_loop(
    base_url: str,
    token: str,
    session_id: str,
    player_id: str,
    args,
) -> int:
    if not session_id:
        # Generate a client-side id before the first request so steering can
        # address the active session while that first request is still running.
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
    path = tempfile.NamedTemporaryFile(
        prefix="madam-turn-", suffix=".wav", delete=False
    ).name
    while True:
        try:
            recorded = record_button(path, args.button_pin, args)
            if recorded is None:
                continue
            done = threading.Event()
            result: dict[str, str | None] = {"path": None}

            def worker() -> None:
                try:
                    result["path"] = assistant_turn_fetch(
                        base_url, token, path, session_id, player_id, args
                    )
                except Exception as exc:  # noqa: BLE001 - keep button loop alive
                    print(f"assistant request failed: {exc}")
                finally:
                    done.set()

            threading.Thread(target=worker, daemon=True).start()
            steer_path = tempfile.NamedTemporaryFile(
                prefix="madam-steer-", suffix=".wav", delete=False
            ).name
            while not done.is_set():
                steer_recorded = record_button_until(
                    steer_path, args.button_pin, args, done
                )
                if steer_recorded is not None:
                    assistant_steer_turn(
                        base_url, token, steer_path, session_id, args
                    )
            if result["path"]:
                play_wav(result["path"], args)
            session_id = str(load_state().get("session_id", session_id))
            if args.once:
                return 0
        except KeyboardInterrupt:
            print("\nstopped")
            return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url", default=env("MADAM_BASE_URL", DEFAULT_BASE_URL)
    )
    parser.add_argument("--token", default=env("MADAM_DEVICE_TOKEN"))
    parser.add_argument(
        "--mode", choices=("game", "assistant"),
        default=env("MADAM_MODE", "game"),
    )
    parser.add_argument("--session-id", default="")
    parser.add_argument("--new-session", action="store_true")
    parser.add_argument("--player-id", default=env("MADAM_PLAYER_ID", "p1"))
    parser.add_argument("--game-id", default="")
    parser.add_argument("--new-game", action="store_true")
    parser.add_argument("--players", default=env("MADAM_PLAYERS", "Vic"))
    parser.add_argument("--subject", default=env("MADAM_SUBJECT", "dieren"))
    parser.add_argument("--max-turns", type=int, default=100)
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
    parser.add_argument("--file", help="upload this WAV once instead of recording")
    parser.add_argument(
        "--record-seconds", type=float, help="fixed-length record once"
    )
    parser.add_argument(
        "--text", help="send text once (game agent or assistant mode)"
    )
    parser.add_argument(
        "--once", action="store_true", help="one button turn, then exit"
    )
    parser.add_argument(
        "--identify", action="store_true", help="identify speaker before turn"
    )
    parser.add_argument("--no-play", action="store_true")
    args = parser.parse_args()

    if not args.token:
        print("MADAM_DEVICE_TOKEN (or --token) is required", file=sys.stderr)
        return 2
    base_url = args.base_url.rstrip("/")
    if args.mode == "assistant":
        session_id = resolve_session(base_url, args)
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
        path = tempfile.NamedTemporaryFile(
            prefix="madam-turn-", suffix=".wav", delete=False
        ).name
        return assistant_button_loop(
            base_url, args.token, session_id, args.player_id, args
        )

    try:
        game_id = resolve_game(base_url, args.token, args)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    if args.text:
        text_mode(base_url, args.token, args.text, game_id, args.player_id)
        return 0
    if args.file:
        turn(base_url, args.token, args.file, game_id, args.player_id, args)
        return 0
    if args.record_seconds:
        path = tempfile.NamedTemporaryFile(
            prefix="madam-turn-", suffix=".wav", delete=False
        ).name
        record_fixed(path, args.record_seconds, args)
        turn(base_url, args.token, path, game_id, args.player_id, args)
        return 0

    path = tempfile.NamedTemporaryFile(
        prefix="madam-turn-", suffix=".wav", delete=False
    ).name
    while True:
        try:
            recorded = record_button(path, args.button_pin, args)
            if recorded is not None:
                turn(base_url, args.token, path, game_id, args.player_id, args)
                if args.once:
                    return 0
        except KeyboardInterrupt:
            print("\nstopped")
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
