#!/usr/bin/env python3
"""Publish the Pi microphone to a LiveKit room as a WebRTC audio track.

This is the first Pi-side transport test. It does not handle the arcade button
yet; the existing /home/vic/km client is deliberately untouched.

For a hardware-free smoke test, use --wav with a 48 kHz PCM WAV file.
"""
from __future__ import annotations

import argparse
import asyncio
import audioop
import logging
import os
import sys
import wave

from livekit import rtc

LOG = logging.getLogger("madam-livekit-pi")


def mono_from_pcm(data: bytes, channels: int) -> bytes:
    if channels == 1:
        return data
    # The ReSpeaker channels can be anti-correlated. Pick the stronger channel
    # for this transport test instead of averaging them to near-silence.
    left = audioop.tomono(data, 2, 1.0, 0.0)
    right = audioop.tomono(data, 2, 0.0, 1.0)
    return right if audioop.rms(right, 2) >= audioop.rms(left, 2) else left


def wav_chunks(path: str, sample_rate: int) -> list[bytes]:
    with wave.open(path, "rb") as source:
        channels = source.getnchannels()
        width = source.getsampwidth()
        rate = source.getframerate()
        data = source.readframes(source.getnframes())
    if width != 2:
        raise ValueError("only 16-bit PCM WAV is supported")
    mono = mono_from_pcm(data, channels)
    if rate != sample_rate:
        mono, _ = audioop.ratecv(mono, 2, 1, rate, sample_rate, None)
    frame_bytes = int(sample_rate * 0.010) * 2  # 10 ms, mono, 16-bit
    chunks = []
    for start in range(0, len(mono), frame_bytes):
        chunk = mono[start : start + frame_bytes]
        if len(chunk) < frame_bytes:
            chunk += b"\x00" * (frame_bytes - len(chunk))
        chunks.append(chunk)
    return chunks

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
    arecord: asyncio.subprocess.Process | None = None
    try:
        LOG.info("connecting to %s", url)
        await room.connect(url, token)
        LOG.info("connected as %s", room.local_participant.identity)

        source = rtc.AudioSource(args.sample_rate, 1, queue_size_ms=500)
        track = rtc.LocalAudioTrack.create_audio_track("microphone", source)
        publication = await room.local_participant.publish_track(
            track,
            rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE),
        )
        LOG.info("published microphone track %s", publication.sid)

        if args.wav:
            chunks = wav_chunks(args.wav, args.sample_rate)
            LOG.info("publishing %d frames from %s", len(chunks), args.wav)
            for index, chunk in enumerate(chunks):
                if args.duration and index * 0.010 >= args.duration:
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
            LOG.info("WAV publish complete")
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
            LOG.info(
                "capturing from %s (%d ch, %d Hz); Ctrl-C to stop",
                args.mic_device,
                args.channels,
                args.sample_rate,
            )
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
    parser.add_argument("--wav", default="", help="publish a WAV instead of arecord")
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

