#!/usr/bin/env python3
"""Cue and record the fixed human STT corpus on the Raspberry Pi.

This is the physical counterpart of ``tools/stt_lab.py``.  It plays a short
beep, records one fixed-length take through the ReSpeaker HAT, then advances to
the next corpus item.  The expected text is stored in ``manifest.json``; do not
show it to the recognizer.  Keep the condition label physically honest
(distance, cloth, fan, etc.).

Runs ON the Pi:
  python3 acoustic_capture.py --corpus /tmp/stt_corpus.json \\
      --condition baseline --out /tmp/human-stt/baseline

The operator should have the printed corpus order in front of them.  Each beep
means "say this item now"; the script records for ``--seconds`` and leaves a
short gap before the next beep.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import time
import wave
from datetime import datetime, timezone
from pathlib import Path


def beep(path: Path, device: str) -> None:
    if not path.is_file():
        subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", "sine=frequency=1000:duration=0.35",
                "-af", "volume=-9dB", "-ar", "48000", "-ac", "2", str(path),
            ],
            check=False,
        )
    subprocess.run(
        ["aplay", "-q", "-D", device, str(path)],
        check=False,
    )


def record(path: Path, seconds: float, device: str) -> None:
    duration = max(1, int(round(seconds)))
    subprocess.run(
        [
            "arecord", "-q", "-D", device,
            "-c", "2", "-r", "48000", "-f", "S16_LE", "-d", str(duration),
            str(path),
        ],
        check=True,
    )


def blink(GPIO, pin: int, count: int = 2) -> None:
    if not pin:
        return
    for _ in range(count):
        GPIO.output(pin, 1)
        time.sleep(0.15)
        GPIO.output(pin, 0)
        time.sleep(0.15)


def wait_for_press(GPIO, pin: int) -> None:
    while GPIO.input(pin):
        time.sleep(0.02)
    time.sleep(0.12)


def wait_for_release(GPIO, pin: int) -> None:
    while not GPIO.input(pin):
        time.sleep(0.02)
    time.sleep(0.12)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--condition", default="baseline")
    parser.add_argument(
        "--device", default="plughw:CARD=seeed2micvoicec"
    )
    parser.add_argument("--seconds", type=float, default=4.0)
    parser.add_argument("--gap", type=float, default=1.5)
    parser.add_argument("--start-delay", type=float, default=8.0)
    parser.add_argument("--prompt-dir", default="")
    parser.add_argument("--button-pin", type=int, default=0)
    parser.add_argument("--led-pin", type=int, default=0)
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    corpus = json.loads(Path(args.corpus).read_text(encoding="utf-8"))
    if args.limit:
        corpus = corpus[: args.limit]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    beep_path = out / "beep.wav"
    beep(beep_path, args.device)

    manifest = {
        "condition": args.condition,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "device": args.device,
        "seconds": args.seconds,
        "items": [],
    }
    GPIO = None
    if args.button_pin:
        import RPi.GPIO as GPIO

        GPIO.setmode(GPIO.BCM)
        GPIO.setwarnings(False)
        GPIO.setup(args.button_pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
        if args.led_pin:
            GPIO.setup(args.led_pin, GPIO.OUT)
            GPIO.output(args.led_pin, 0)
    print(f"Condition {args.condition}: {len(corpus)} items")
    if args.button_pin:
        print("For each item: listen for the beep/LED, press the button, speak.")
    else:
        print(f"Starting in {args.start_delay:.0f}s")
        time.sleep(max(0.0, args.start_delay))
    for index, item in enumerate(corpus, start=1):
        target = out / f"{index:02d}_{item['id']}.wav"
        print(
            f"{index:02d}/{len(corpus)} {item['id']}: {item.get('text')!r} "
            f"-> {target.name}"
        )
        prompt_audio = None
        if args.prompt_dir and item.get("text"):
            candidate = Path(args.prompt_dir) / f"{item['id']}.wav"
            if candidate.is_file():
                prompt_audio = candidate
        if prompt_audio is not None:
            subprocess.run(
                ["aplay", "-q", "-D", args.device, str(prompt_audio)],
                check=False,
            )
            time.sleep(0.25)
        beep(beep_path, args.device)
        if GPIO is not None:
            blink(GPIO, args.led_pin, 3)
            wait_for_press(GPIO, args.button_pin)
            if args.led_pin:
                GPIO.output(args.led_pin, 1)
        time.sleep(0.25)
        record(target, args.seconds, args.device)
        if GPIO is not None:
            if args.led_pin:
                GPIO.output(args.led_pin, 0)
            wait_for_release(GPIO, args.button_pin)
        with wave.open(str(target), "rb") as handle:
            duration = handle.getnframes() / max(1, handle.getframerate())
        manifest["items"].append(
            {
                "index": index,
                "id": item["id"],
                "text": item.get("text", ""),
                "expected": item.get("expected", item.get("text", "")),
                "kind": item.get("kind", "phrase"),
                "file": target.name,
                "duration_s": round(duration, 3),
            }
        )
        time.sleep(max(0.0, args.gap))
    if GPIO is not None:
        GPIO.cleanup()
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"done: {out / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
