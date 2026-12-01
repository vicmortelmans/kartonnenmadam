#!/usr/bin/env python3
"""Kartonnen Madam hardware self-test (runs ON the Raspberry Pi).

Exercises the console button (GPIO27, active low), the button LED (GPIO17),
microphone capture (USB audio adapter) and speaker playback (on-board jack).

Examples
--------
  ./hw_check.py pins
  ./hw_check.py led --blinks 5
  ./hw_check.py button --seconds 15        # press the button while it runs
  ./hw_check.py loop                        # hold button, speak, release, hear it back
  ./hw_check.py record --seconds 5
  ./hw_check.py play --freq 440 --seconds 1 --volume 0.15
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

LED_PIN = 17
BUTTON_PIN = 27
MIC_DEVICE = os.environ.get("KM_MIC_DEVICE", "plughw:CARD=Device")
# Empty = use the PipeWire default sink (kept on the Pi jack by the WirePlumber
# rule in tools/51-usb-sink-low-priority.lua). Override with KM_SINK=name/id.
SINK_NAME = os.environ.get("KM_SINK")


def _gpio():
    import RPi.GPIO as GPIO

    GPIO.setmode(GPIO.BCM)
    GPIO.setwarnings(False)
    return GPIO


def cmd_pins(_args):
    GPIO = _gpio()
    GPIO.setup(LED_PIN, GPIO.OUT)
    GPIO.setup(BUTTON_PIN, GPIO.IN, pull_up_down=GPIO.PUD_UP)
    print(f"LED    GPIO{LED_PIN} = {GPIO.input(LED_PIN)} (output)")
    print(f"BUTTON GPIO{BUTTON_PIN} = {GPIO.input(BUTTON_PIN)} (input, 1 = released)")
    print("raw pinctrl:")
    subprocess.run(["pinctrl", "get", str(LED_PIN)])
    subprocess.run(["pinctrl", "get", str(BUTTON_PIN)])
    GPIO.cleanup()


def cmd_led(args):
    GPIO = _gpio()
    GPIO.setup(LED_PIN, GPIO.OUT)
    pwm = GPIO.PWM(LED_PIN, 100)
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
        GPIO.cleanup(LED_PIN)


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
    GPIO.setup(LED_PIN, GPIO.OUT, initial=GPIO.LOW)
    GPIO.setup(BUTTON_PIN, GPIO.IN, pull_up_down=GPIO.PUD_UP)
    print("Hold the button, speak, release. Ctrl-C to stop.")
    try:
        while True:
            while GPIO.input(BUTTON_PIN):
                time.sleep(0.01)
            path = f"/tmp/km_loop_{int(time.time())}.wav"
            print("recording … (release when done)")
            GPIO.output(LED_PIN, 1)
            rec = subprocess.Popen(
                ["arecord", "-q", "-D", MIC_DEVICE, "-c", "1", "-r", "48000",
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
            GPIO.output(LED_PIN, 0)
            print(f"recorded {path}")
            _volumedetect(path)
            print("playing back …")
            cmd = ["pw-play"]
            if SINK_NAME:
                cmd += ["--target", SINK_NAME]
            subprocess.run(cmd + [path], check=False)
            if args.once:
                break
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        GPIO.cleanup()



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
    print(f"Recording {seconds}s from {MIC_DEVICE} -> {path}")
    try:
        subprocess.run(
            ["arecord", "-D", MIC_DEVICE, "-c", "1", "-r", "48000",
             "-f", "S16_LE", "-d", str(seconds), path],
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
         "-ar", "48000", "-ac", "2", path],
        check=True,
    )


def cmd_play(args):
    path = args.path or os.path.join(tempfile.gettempdir(), "km_tone.wav")
    if not args.path:
        _ffmpeg_tone(args.freq, args.seconds, path)
    print(f"Playing {path} to {SINK_NAME or 'default sink'} at volume {args.volume:.2f}")
    cmd = ["pw-play", "--volume", f"{args.volume:.2f}"]
    if SINK_NAME:
        cmd += ["--target", SINK_NAME]
    subprocess.run(cmd + [path], check=False)
    print("done")


def cmd_all(args):
    cmd_pins(args)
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
    p.add_argument("--volume", type=float, default=0.15)
    p.add_argument("--path", help="play this file instead of a generated tone")
    p.set_defaults(func=cmd_play)

    sub.add_parser("all", help="pins, LED, record, play, button").set_defaults(
        func=cmd_all
    )

    args = parser.parse_args()
    if shutil.which("pinctrl") is None:
        print("warning: pinctrl not found", file=sys.stderr)
    sys.exit(args.func(args) or 0)


if __name__ == "__main__":
    main()

