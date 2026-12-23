#!/usr/bin/env python3
"""Minimal LiveKit host listener.

This is the first transport verification step: it joins a room, subscribes to
remote microphone audio, logs levels and optionally records the received audio
as a WAV file. It is intentionally not an agent yet.
"""
from __future__ import annotations

import argparse
import asyncio
import audioop
import logging
import os
import re
import time
import wave
from pathlib import Path

from livekit import api, rtc

LOG = logging.getLogger("madam-livekit-host")


def make_token(url_room: str, identity: str) -> str:
    token = os.environ.get("LIVEKIT_TOKEN", "").strip()
    if token:
        return token
    key = os.environ.get("LIVEKIT_API_KEY", "")
    secret = os.environ.get("LIVEKIT_API_SECRET", "")
    if not key or not secret:
        raise RuntimeError(
            "set LIVEKIT_TOKEN or LIVEKIT_API_KEY/LIVEKIT_API_SECRET"
        )
    return (
        api.AccessToken(key, secret)
        .with_identity(identity)
        .with_name(identity)
        .with_grants(api.VideoGrants(room_join=True, room=url_room))
        .to_jwt()
    )


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value)[:80] or "audio"


async def record_track(
    track: rtc.Track,
    participant: rtc.RemoteParticipant,
    args: argparse.Namespace,
) -> None:
    if track.kind != rtc.TrackKind.KIND_AUDIO:
        return
    if not isinstance(track, rtc.RemoteAudioTrack):
        return

    stream = rtc.AudioStream.from_track(
        track=track,
        sample_rate=args.sample_rate,
        num_channels=1,
    )
    path = None
    wav = None
    if not args.no_record:
        record_dir = Path(args.record_dir)
        record_dir.mkdir(parents=True, exist_ok=True)
        path = record_dir / (
            f"{safe_name(args.room)}-{safe_name(participant.identity)}.wav"
        )
        wav = wave.open(str(path), "wb")
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(args.sample_rate)
        LOG.info("recording %s to %s", participant.identity, path)

    frames = 0
    last_log = time.monotonic()
    try:
        async for event in stream:
            frame = event.frame
            data = frame.data.tobytes()
            if wav is not None:
                wav.writeframes(data)
            frames += frame.samples_per_channel
            now = time.monotonic()
            if now - last_log >= 1.0:
                rms = audioop.rms(data, 2) if data else 0
                seconds = frames / args.sample_rate
                LOG.info(
                    "%s: %.1fs audio, last frame RMS=%d",
                    participant.identity,
                    seconds,
                    rms,
                )
                last_log = now
    except asyncio.CancelledError:
        raise
    except Exception:
        LOG.exception("audio stream failed for %s", participant.identity)
    finally:
        await stream.aclose()
        if wav is not None:
            wav.close()
            LOG.info("closed %s", path)


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url",
        default=os.environ.get("LIVEKIT_URL", "ws://127.0.0.1:7880"),
        help="LiveKit WebSocket URL",
    )
    parser.add_argument(
        "--room",
        default=os.environ.get("LIVEKIT_ROOM", "madam-livekit-test"),
        help="room name",
    )
    parser.add_argument(
        "--identity",
        default=os.environ.get("LIVEKIT_IDENTITY", "host"),
        help="host participant identity",
    )
    parser.add_argument("--record-dir", default="recordings")
    parser.add_argument("--sample-rate", type=int, default=48000)
    parser.add_argument("--no-record", action="store_true")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not args.debug:
        logging.getLogger("livekit").setLevel(logging.ERROR)

    token = make_token(args.room, args.identity)
    room = rtc.Room()
    tasks: set[asyncio.Task[None]] = set()

    def on_track_subscribed(
        track: rtc.Track,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant,
    ) -> None:
        LOG.info(
            "track subscribed: participant=%s sid=%s kind=%s",
            participant.identity,
            publication.sid,
            track.kind,
        )
        task = asyncio.create_task(record_track(track, participant, args))
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    def on_participant_connected(participant: rtc.RemoteParticipant) -> None:
        LOG.info("participant connected: %s", participant.identity)

    def on_disconnected(reason: rtc.DisconnectReason.ValueType) -> None:
        LOG.info("disconnected: %s", reason)

    room.on("track_subscribed", on_track_subscribed)
    room.on("participant_connected", on_participant_connected)
    room.on("disconnected", on_disconnected)

    LOG.info("connecting to %s room=%s identity=%s", args.url, args.room, args.identity)
    await room.connect(args.url, token)
    LOG.info("connected; waiting for microphone tracks")
    try:
        while True:
            await asyncio.sleep(1)
    except KeyboardInterrupt:
        LOG.info("interrupted")
    finally:
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await room.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
