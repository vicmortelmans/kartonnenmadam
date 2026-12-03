#!/usr/bin/env python3
"""Kartonnen Madam hardware self-test (runs ON the Raspberry Pi).

Exercises the button, optional button LED, microphone capture and speaker
playback.

Current hardware defaults (2026-12-03):
  * board:    ReSpeaker 2-Mics Pi HAT V2.0, card "seeed2micvoicec"
  * speaker:  HAT JST amplifier (fed from LINE/LEFT_LOP)
  * button:   HAT user button on GPIO17 (the arcade button is disconnected)
  * LED:      none (set KM_LED_PIN=17 for the old AIY button LED)
  * backend:  ALSA direct (aplay/arecord)

Override with environment variables:
  KM_BACKEND=alsa|pipewire   (default alsa)
  KM_MIC_DEVICE=plughw:CARD=seeed2micvoicec
  KM_OUT_DEVICE=plughw:CARD=seeed2micvoicec
  KM_MIC_CHANNELS=2
  KM_BUTTON_PIN=17           (27 for the old AIY arcade button)
  KM_LED_PIN=17              (unset for the HAT)
  KM_SINK=<pipewire sink name/id>  (pipewire backend only)

Examples
--------
  ./hw_check.py pins
  ./hw_check.py button --seconds 15        # press the HAT button while it runs
  ./hw_check.py record --seconds 5         # mics + level report
  ./hw_check.py play --freq 440 --seconds 1 --volume 0.3
  ./hw_check.py loop                       # hold button, speak, release, hear it
  ./hw_check.py all
"""
import argparse
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

LED_PIN = os.environ.get("KM_LED_PIN")
BUTTON_PIN = int(os.environ.get("KM_BUTTON_PIN", "17"))
BACKEND = os.environ.get("KM_BACKEND", "alsa").lower()
MIC_DEVICE = os.environ.get(
    "KM_MIC_DEVICE", "plughw:CARD=seeed2micvoicec"
)
OUT_DEVICE = os.environ.get(
    "KM_OUT_DEVICE", "plughw:CARD=seeed2micvoicec"
)
MIC_CHANNELS = int(os.environ.get("KM_MIC_CHANNELS", "2"))
SINK_NAME = os.environ.get("KM_SINK")


def _gpio():
    import RPi.GPIO as GPIO

    GPIO.setmode(GPIO.BCM)
    GPIO.setwarnings(False)
    return GPIO


def cmd_pins(_args):
    GPIO = _gpio()
    GPIO.setup(BUTTON_PIN, GPIO.IN, pull_up_down=GPIO.PUD_UP)
    print(f"BUTTON GPIO{BUTTON_PIN} = {GPIO.input(BUTTON_PIN)} (input, 1 = released)")
    if LED_PIN:
        GPIO.setup(int(LED_PIN), GPIO.OUT)
        print(f"LED    GPIO{LED_PIN} = {GPIO.input(int(LED_PIN))} (output)")
        subprocess.run(["pinctrl", "get", str(LED_PIN)])
    else:
        print("LED    not configured (set KM_LED_PIN for the AIY button LED)")
    print("raw pinctrl:")
    subprocess.run(["pinctrl", "get", str(BUTTON_PIN)])
    GPIO.cleanup()


def cmd_led(args):
    if not LED_PIN:
        print("No LED configured; set KM_LED_PIN (the HAT has no GPIO LED).")
        return 1
    GPIO = _gpio()
    GPIO.setup(int(LED_PIN), GPIO.OUT)
    pwm = GPIO.PWM(int(LED_PIN), 100)
    pwm.start(0)
    try:
        for i in range(args.blinks):
            print(f"LED on  ({i + 1}/{args.blinks})")
            pwm.ChangeDutyCycle(args.brightness)
            time.sleep(args.on)
            pwm.ChangeDutyCycle(0)
            time.sleep(args.off)
        if args.hold:
            print(f"LED held on for {args.hold}s")
            pwm.ChangeDutyCycle(args.brightness)
            time.sleep(args.hold)
    finally:
        pwm.ChangeDutyCycle(0)
        pwm.stop()
        GPIO.cleanup(int(LED_PIN))
    return 0


def cmd_button(args):
    GPIO = _gpio()
    GPIO.setup(BUTTON_PIN, GPIO.IN, pull_up_down=GPIO.PUD_UP)
    start = time.monotonic()
    last = GPIO.input(BUTTON_PIN)
    print(f"Watching GPIO{BUTTON_PIN} for {args.seconds}s - press the button now.")
    events = 0
    try:
        while time.monotonic() - start < args.seconds:
            now = GPIO.input(BUTTON_PIN)
            if now != last:
                stamp = time.monotonic() - start
                print(f"{stamp:6.2f}s  {'PRESSED' if now == 0 else 'released'}")
                events += 1
                last = now
            time.sleep(0.01)
    finally:
        GPIO.cleanup(BUTTON_PIN)
    print(f"done - {events} transition(s)")


def cmd_loop(args):
    """Push-to-talk loop: hold the button, speak, release, hear it back."""
    GPIO = _gpio()
    if LED_PIN:
        GPIO.setup(int(LED_PIN), GPIO.OUT, initial=GPIO.LOW)
    GPIO.setup(BUTTON_PIN, GPIO.IN, pull_up_down=GPIO.PUD_UP)
    print("Hold the button, speak, release. Ctrl-C to stop.")
    try:
        while True:
            while GPIO.input(BUTTON_PIN):
                time.sleep(0.01)
            path = f"/tmp/km_loop_{int(time.time())}.wav"
            print("recording … (release when done)")
            if LED_PIN:
                GPIO.output(int(LED_PIN), 1)
            rec = subprocess.Popen(
                ["arecord", "-q", "-D", MIC_DEVICE,
                 "-c", str(MIC_CHANNELS), "-r", "48000",
                 "-f", "S16_LE", path]
            )
            while not GPIO.input(BUTTON_PIN):
                time.sleep(0.01)
            time.sleep(0.15)  # keep the tail of the last word
            rec.send_signal(signal.SIGINT)
            try:
                rec.wait(timeout=5)
            except subprocess.TimeoutExpired:
                rec.kill()
            if LED_PIN:
                GPIO.output(int(LED_PIN), 0)
            print(f"recorded {path}")
            _volumedetect(path)
            normalized = path.replace(".wav", "_norm.wav")
            subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                 "-i", path, "-af", "volume=2.0,alimiter=limit=0.8",
                 "-ar", "48000", normalized],
                check=False,
            )
            playback = normalized if os.path.exists(normalized) else path
            print("playing back …")
            _play(playback)
            if args.once:
                break
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        GPIO.cleanup()


def _volumedetect(path):
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", path, "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True,
        text=True,
    ).stderr
    for line in out.splitlines():
        if "mean_volume" in line or "max_volume" in line:
            print("  " + line.strip().split("] ", 1)[-1])


def cmd_record(args):
    path = args.path or os.path.join(tempfile.gettempdir(), "km_mic.wav")
    seconds = max(1, int(round(args.seconds)))
    print(f"Recording {seconds}s from {MIC_DEVICE} -> {path}", flush=True)
    print("  speak now (normal volume, ~20 cm from the mic) …", flush=True)
    try:
        subprocess.run(
            ["arecord", "-D", MIC_DEVICE, "-c", str(MIC_CHANNELS),
             "-r", "48000", "-f", "S16_LE", "-d", str(seconds), path],
            check=True,
        )
    except subprocess.CalledProcessError as exc:
        print(f"arecord failed: {exc}")
        return 1
    _volumedetect(path)
    print("  (a working mic in a quiet room shows max_volume well above -50 dB)")
    return 0


def _ffmpeg_tone(freq, seconds, path):
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}",
         "-af", "volume=4.0",  # sine defaults to -18 dBFS; make it about -6 dBFS
         "-ar", "48000", "-ac", "2", path],
        check=True,
    )


def _play(path, volume=1.0):
    """Play a WAV through ALSA (default) or PipeWire."""
    if BACKEND == "pipewire":
        cmd = ["pw-play", "--volume", f"{volume:.2f}"]
        if SINK_NAME:
            cmd += ["--target", SINK_NAME]
        where = SINK_NAME or "default sink"
    else:
        if abs(volume - 1.0) > 0.001:
            scaled = os.path.join(tempfile.gettempdir(), "km_scaled.wav")
            subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                 "-i", path, "-af", f"volume={volume:.3f}", scaled],
                check=True,
            )
            path = scaled
        cmd = ["aplay", "-q", "-D", OUT_DEVICE]
        where = OUT_DEVICE
    print(f"Playing via {BACKEND} ({where}) …")
    try:
        rc = subprocess.run(cmd + [path], check=False, timeout=120).returncode
        if rc != 0:
            print(f"playback failed (exit {rc})")
    except subprocess.TimeoutExpired:
        print("playback timed out - device problem?")


def cmd_play(args):
    path = args.path or os.path.join(tempfile.gettempdir(), "km_tone.wav")
    if not args.path:
        _ffmpeg_tone(args.freq, args.seconds, path)
    where = OUT_DEVICE if BACKEND == "alsa" else (SINK_NAME or "default sink")
    print(f"Playing {path} on {where} at volume {args.volume:.2f}")
    _play(path, args.volume)
    print("done")


def _band_level(path, freq):
    out = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", path, "-af",
         f"bandpass=f={freq}:width_type=h:w=100,volumedetect", "-f", "null", "-"],
        capture_output=True,
        text=True,
    ).stderr
    for line in out.splitlines():
        if "max_volume" in line:
            print("  " + line.strip().split("] ", 1)[-1])


def cmd_cable_loop(args):
    """Prove the adapter's ADC works, independently of the microphone."""
    seconds = max(2, int(round(args.seconds)))
    tone = os.path.join(tempfile.gettempdir(), "km_cable_tone.wav")
    quiet = os.path.join(tempfile.gettempdir(), "km_cable_tone_quiet.wav")
    rec_path = os.path.join(tempfile.gettempdir(), "km_cable_rec.wav")
    _ffmpeg_tone(440, seconds, tone)
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", tone,
         "-af", "volume=0.03", quiet],
        check=True,
    )
    print("Cable loopback: connect a 3.5 mm male-male cable from the adapter's")
    print("output (green) to its microphone input, then let this run.")
    print(f"Recording {seconds}s while playing a quiet 440 Hz tone …")
    rec = subprocess.Popen(
        ["arecord", "-q", "-D", MIC_DEVICE, "-c", "1", "-r", "48000",
         "-f", "S16_LE", "-d", str(seconds), rec_path]
    )
    time.sleep(0.4)
    _play(quiet)
    try:
        rec.wait(timeout=seconds + 5)
    except subprocess.TimeoutExpired:
        rec.kill()
    _volumedetect(rec_path)
    _band_level(rec_path, 440)
    print("  A 440 Hz peak well above the broadband floor means the ADC works;")
    print("  then the microphone itself (or its plug/bias) is the fault.")


def cmd_all(args):
    cmd_pins(args)
    if LED_PIN:
        cmd_led(argparse.Namespace(blinks=3, on=0.4, off=0.4, brightness=80, hold=0))
    cmd_record(argparse.Namespace(seconds=4, path=None))
    cmd_play(argparse.Namespace(seconds=1.0, freq=440, volume=0.15, path=None))
    cmd_button(argparse.Namespace(seconds=10))


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("pins", help="print pin states").set_defaults(func=cmd_pins)

    p = sub.add_parser("led", help="blink the button LED")
    p.add_argument("--blinks", type=int, default=5)
    p.add_argument("--on", type=float, default=0.3)
    p.add_argument("--off", type=float, default=0.3)
    p.add_argument("--brightness", type=float, default=100)
    p.add_argument("--hold", type=float, default=0)
    p.set_defaults(func=cmd_led)

    p = sub.add_parser("button", help="watch the button")
    p.add_argument("--seconds", type=float, default=15)
    p.set_defaults(func=cmd_button)

    p = sub.add_parser("loop", help="hold button, speak, release, hear it back")
    p.add_argument("--once", action="store_true", help="do one take and exit")
    p.set_defaults(func=cmd_loop)

    p = sub.add_parser("record", help="record from the microphone and report levels")
    p.add_argument("--seconds", type=float, default=5)
    p.add_argument("--path")
    p.set_defaults(func=cmd_record)

    p = sub.add_parser("play", help="play a test tone on the speaker")
    p.add_argument("--freq", type=float, default=440)
    p.add_argument("--seconds", type=float, default=1.0)
    p.add_argument("--volume", type=float, default=0.3)
    p.add_argument("--path", help="play this file instead of a generated tone")
    p.set_defaults(func=cmd_play)

    p = sub.add_parser("cable-loop", help="prove the ADC with an output-to-mic cable")
    p.add_argument("--seconds", type=float, default=5)
    p.set_defaults(func=cmd_cable_loop)

    sub.add_parser("all", help="pins, LED, record, play, button").set_defaults(
        func=cmd_all
    )

    args = parser.parse_args()
    if shutil.which("pinctrl") is None:
        print("warning: pinctrl not found", file=sys.stderr)
    sys.exit(args.func(args) or 0)


if __name__ == "__main__":
    main()

