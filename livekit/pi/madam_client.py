#!/usr/bin/env python3
"""Pi LiveKit client with microphone, arcade button and LED control.

The Pi publishes its microphone as before and maps button events to LiveKit
data messages on the ``madam.control`` topic. The host agent can return LED
commands on the same topic. This is a new file; the legacy /home/vic/km client
is not touched.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import threading
import time

from livekit import rtc

from publish_mic import mono_from_pcm, wav_chunks

LOG = logging.getLogger("madam-livekit-pi-client")
CONTROL_TOPIC = "madam.control"


class GpioControl:
    """Minimal GPIO27 button / GPIO22 LED wrapper, same pins as the old kit."""

    def __init__(self, button_pin: int, led_pin: int, active_low: bool) -> None:
        import RPi.GPIO as GPIO  # noqa: N813

        self.GPIO = GPIO
        self.button_pin = button_pin
        self.led_pin = led_pin
        self.active_low = active_low
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.queue: asyncio.Queue[dict] | None = None
        self.loop: asyncio.AbstractEventLoop | None = None

        GPIO.setmode(GPIO.BCM)
        GPIO.setwarnings(False)
        GPIO.setup(button_pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
        GPIO.setup(led_pin, GPIO.OUT)
        self.set_led(False)

    def set_led(self, on: bool) -> None:
        level = (
            (0 if on else 1) if self.active_low else (1 if on else 0)
        )
        self.GPIO.output(self.led_pin, level)
        LOG.info("LED %s", "on" if on else "off")

    def start(
        self,
        loop: asyncio.AbstractEventLoop,
        queue: asyncio.Queue[dict],
    ) -> None:
        self.loop = loop
        self.queue = queue
        self.thread = threading.Thread(target=self._watch, daemon=True)
        self.thread.start()

    def _watch(self) -> None:
        assert self.queue is not None and self.loop is not None
        try:
            while not self.stop_event.is_set():
                if self.GPIO.input(self.button_pin) == 0:
                    pressed = time.monotonic()
                    while (
                        not self.stop_event.is_set()
                        and self.GPIO.input(self.button_pin) == 0
                    ):
                        time.sleep(0.02)
                    duration_ms = int((time.monotonic() - pressed) * 1000)
                    event = "short" if duration_ms <= 800 else "long"
                    payload = {
                        "type": "button",
                        "event": event,
                        "duration_ms": duration_ms,
                        "ts_ms": int(time.time() * 1000),
                    }
                    self.loop.call_soon_threadsafe(self.queue.put_nowait, payload)
                time.sleep(0.02)
        finally:
            self.GPIO.cleanup([self.button_pin, self.led_pin])

    def close(self) -> None:
        self.set_led(False)
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=2)

async def run(args: argparse.Namespace) -> int:
    token = os.environ.get("LIVEKIT_TOKEN", "").strip()
    if not token:
        print("LIVEKIT_TOKEN is required", file=sys.stderr)
        return 2
    url = args.url or os.environ.get("LIVEKIT_URL", "")
    if not url:
        print("LIVEKIT_URL or --url is required", file=sys.stderr)
        return 2

    room = rtc.Room()
    source: rtc.AudioSource | None = None
    mic_track: rtc.LocalAudioTrack | None = None
    arecord: asyncio.subprocess.Process | None = None
    gpio: GpioControl | None = None
    events: asyncio.Queue[dict] = asyncio.Queue()
    agent_ready = asyncio.Event()
    control_task: asyncio.Task | None = None
    simulate_task: asyncio.Task | None = None
    playback_tasks: set[asyncio.Task] = set()
    unmute_task: asyncio.Task | None = None
    desired_state = "idle"

    async def unmute_later(delay: float) -> None:
        await asyncio.sleep(delay)
        if desired_state == "listening" and mic_track is not None:
            mic_track.unmute()
            LOG.info("microphone unmuted after %.2fs listening tail", delay)

    def apply_state(state: str, reason: str = "") -> None:
        nonlocal desired_state, unmute_task
        desired_state = state
        if gpio is not None:
            gpio.set_led(state in {"listening", "thinking", "speaking"})
        if unmute_task is not None:
            unmute_task.cancel()
            unmute_task = None
        if mic_track is not None:
            if state == "listening":
                delay = 0.8 if "agent_listening" in reason else 0.15
                unmute_task = asyncio.create_task(unmute_later(delay))
            else:
                mic_track.mute()
        LOG.info("state applied: %s (reason=%s)", state, reason or "-")

    async def play_track(
        track: rtc.Track,
        participant: rtc.RemoteParticipant,
    ) -> None:
        if args.no_play or track.kind != rtc.TrackKind.KIND_AUDIO:
            return
        if not isinstance(track, rtc.RemoteAudioTrack):
            return
        if mic_track is not None:
            mic_track.mute()
        LOG.info("playing agent audio from %s", participant.identity)
        proc = await asyncio.create_subprocess_exec(
            "aplay",
            "-q",
            "-D",
            args.out_device,
            "-f",
            "S16_LE",
            "-r",
            str(args.sample_rate),
            "-c",
            "1",
            "-t",
            "raw",
            stdin=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        stream = rtc.AudioStream.from_track(
            track=track,
            sample_rate=args.sample_rate,
            num_channels=1,
        )
        try:
            async for event in stream:
                assert proc.stdin is not None
                proc.stdin.write(event.frame.data.tobytes())
                await proc.stdin.drain()
        except asyncio.CancelledError:
            raise
        except Exception:
            LOG.exception("agent playback failed")
        finally:
            await stream.aclose()
            if proc.stdin is not None:
                proc.stdin.close()
            try:
                await proc.wait()
            except asyncio.TimeoutError:
                proc.kill()

    def on_track_subscribed(
        track: rtc.Track,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant,
    ) -> None:
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            task = asyncio.create_task(play_track(track, participant))
            playback_tasks.add(task)
            task.add_done_callback(playback_tasks.discard)

    async def send_control(payload: dict) -> None:
        await room.local_participant.publish_data(
            json.dumps(payload, separators=(",", ":")).encode("utf-8"),
            reliable=True,
            topic=CONTROL_TOPIC,
        )

    def on_data(packet: rtc.DataPacket) -> None:
        if packet.topic != CONTROL_TOPIC:
            return
        try:
            message = json.loads(packet.data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            LOG.warning("invalid control payload")
            return
        LOG.info("control from host: %s", message)
        if message.get("type") == "state":
            apply_state(
                str(message.get("state", "idle")),
                str(message.get("reason", "")),
            )
        if message.get("type") == "agent_ready":
            agent_ready.set()
            apply_state(str(message.get("state", "idle")), "agent_ready")
        if message.get("type") == "led" and gpio is not None:
            gpio.set_led(message.get("state") == "on")

    async def control_loop() -> None:
        while True:
            event = await events.get()
            # A button press can arrive before the agent is auto-dispatched and
            # before its data handler exists. Queue it until agent_ready.
            await agent_ready.wait()
            await send_control(event)

    async def simulate_button() -> None:
        await asyncio.sleep(args.simulate_delay)
        duration = 120 if args.simulate_event == "short" else 1400
        await events.put(
            {
                "type": "button",
                "event": args.simulate_event,
                "duration_ms": duration,
                "ts_ms": int(time.time() * 1000),
                "simulated": True,
            }
        )

    try:
        if not args.no_gpio:
            gpio = GpioControl(
                args.button_pin,
                args.led_pin,
                args.led_active_low,
            )
            gpio.start(asyncio.get_running_loop(), events)

        room.on("data_received", on_data)
        room.on("track_subscribed", on_track_subscribed)
        LOG.info("connecting to %s", url)
        await room.connect(url, token)
        LOG.info("connected as %s", room.local_participant.identity)
        await send_control(
            {
                "type": "hello",
                "device": "pi",
                "capabilities": ["button", "led"],
            }
        )

        control_task = asyncio.create_task(control_loop())
        if args.simulate_button:
            simulate_task = asyncio.create_task(simulate_button())

        source = rtc.AudioSource(args.sample_rate, 1, queue_size_ms=500)
        track = rtc.LocalAudioTrack.create_audio_track("microphone", source)
        mic_track = track
        publication = await room.local_participant.publish_track(
            track,
            rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE),
        )
        track.mute()
        LOG.info("published microphone track %s (muted until listening)", publication.sid)

        if args.wav:
            if args.start_delay:
                LOG.info("waiting %.1fs before WAV publish", args.start_delay)
                await asyncio.sleep(args.start_delay)
            chunks = wav_chunks(args.wav, args.sample_rate)
            LOG.info("publishing %d frames from %s", len(chunks), args.wav)
            loop_started = asyncio.get_running_loop().time()
            while True:
                published = 0
                for chunk in chunks:
                    if args.duration and (
                        asyncio.get_running_loop().time() - loop_started
                        >= args.duration
                    ):
                        break
                    await source.capture_frame(
                        rtc.AudioFrame(
                            chunk,
                            args.sample_rate,
                            1,
                            int(args.sample_rate * 0.010),
                        )
                    )
                    await asyncio.sleep(0.010)
                    published += 1
                if args.duration and (
                    asyncio.get_running_loop().time() - loop_started
                    >= args.duration
                ):
                    break
                if not args.loop_wav:
                    break
            LOG.info("WAV publish complete")
            if args.hold_seconds:
                await asyncio.sleep(args.hold_seconds)
        else:
            frame_bytes = int(args.sample_rate * 0.010) * 2 * args.channels
            arecord = await asyncio.create_subprocess_exec(
                "arecord",
                "-q",
                "-D",
                args.mic_device,
                "-c",
                str(args.channels),
                "-r",
                str(args.sample_rate),
                "-f",
                "S16_LE",
                "-t",
                "raw",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            LOG.info("capturing from %s; Ctrl-C to stop", args.mic_device)
            assert arecord.stdout is not None
            started = asyncio.get_running_loop().time()
            while True:
                if args.duration and (
                    asyncio.get_running_loop().time() - started >= args.duration
                ):
                    break
                chunk = await arecord.stdout.readexactly(frame_bytes)
                mono = mono_from_pcm(chunk, args.channels)
                await source.capture_frame(
                    rtc.AudioFrame(
                        mono,
                        args.sample_rate,
                        1,
                        int(args.sample_rate * 0.010),
                    )
                )

    except asyncio.IncompleteReadError:
        LOG.info("microphone stream ended")
    except KeyboardInterrupt:
        LOG.info("interrupted")
    finally:
        for task in (simulate_task, control_task):
            if task is not None:
                task.cancel()
        for task in playback_tasks:
            task.cancel()
        pending = list(playback_tasks)
        if simulate_task is not None:
            pending.append(simulate_task)
        if control_task is not None:
            pending.append(control_task)
        if unmute_task is not None:
            pending.append(unmute_task)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        if arecord is not None and arecord.returncode is None:
            arecord.terminate()
            try:
                await arecord.wait()
            except asyncio.TimeoutError:
                arecord.kill()
        if source is not None:
            try:
                await source.aclose()
            except Exception:
                pass
        if gpio is not None:
            gpio.close()
        await room.disconnect()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="", help="LiveKit WebSocket URL")
    parser.add_argument(
        "--mic-device",
        default="plughw:CARD=seeed2micvoicec",
        help="ALSA capture device",
    )
    parser.add_argument("--channels", type=int, default=2)
    parser.add_argument("--sample-rate", type=int, default=48000)
    parser.add_argument("--duration", type=float, default=0.0)
    parser.add_argument("--start-delay", type=float, default=0.0)
    parser.add_argument("--wav", default="", help="publish a WAV instead of arecord")
    parser.add_argument(
        "--loop-wav",
        action="store_true",
        help="repeat the WAV until duration or Ctrl-C",
    )
    parser.add_argument(
        "--out-device",
        default="plughw:CARD=seeed2micvoicec",
        help="ALSA playback device for agent TTS",
    )
    parser.add_argument(
        "--no-play",
        action="store_true",
        help="do not subscribe/play agent audio",
    )
    parser.add_argument(
        "--hold-seconds",
        type=float,
        default=0.0,
        help="keep the room open after a WAV publish",
    )
    parser.add_argument("--button-pin", type=int, default=27)
    parser.add_argument("--led-pin", type=int, default=22)
    parser.add_argument("--led-active-low", action="store_true")
    parser.add_argument("--no-gpio", action="store_true")
    parser.add_argument(
        "--simulate-button",
        action="store_true",
        help="send one button event after connect",
    )
    parser.add_argument(
        "--simulate-event",
        choices=["short", "long"],
        default="short",
        help="event sent by --simulate-button",
    )
    parser.add_argument(
        "--simulate-delay",
        type=float,
        default=1.0,
        help="seconds before the simulated button event",
    )
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not args.debug:
        logging.getLogger("livekit").setLevel(logging.ERROR)
    return asyncio.run(run(args))


if __name__ == "__main__":
    raise SystemExit(main())

