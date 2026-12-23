#!/usr/bin/env python3
"""Generate a LiveKit access token for local WebRTC testing.

Reads LIVEKIT_API_KEY and LIVEKIT_API_SECRET from the environment. The API
secret is never printed; only the resulting JWT is written to stdout.
"""
from __future__ import annotations

import argparse
import datetime
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from livekit import api

# Make the helper work whether or not the caller remembered `set -a`.
load_dotenv(Path(__file__).resolve().parents[1] / ".env")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--identity", required=True, help="participant identity")
    parser.add_argument("--room", required=True, help="room name")
    parser.add_argument("--name", default="", help="display name")
    parser.add_argument(
        "--ttl-hours",
        type=float,
        default=6.0,
        help="token lifetime in hours (default: 6)",
    )
    args = parser.parse_args()

    key = os.environ.get("LIVEKIT_API_KEY", "")
    secret = os.environ.get("LIVEKIT_API_SECRET", "")
    if not key or not secret:
        print(
            "LIVEKIT_API_KEY and LIVEKIT_API_SECRET are missing from the "
            "environment and livekit/.env",
            file=sys.stderr,
        )
        return 2

    token = (
        api.AccessToken(key, secret)
        .with_identity(args.identity)
        .with_name(args.name or args.identity)
        .with_ttl(datetime.timedelta(hours=float(args.ttl_hours)))
        .with_grants(
            api.VideoGrants(
                room_join=True,
                room=args.room,
            )
        )
        .to_jwt()
    )
    print(token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
