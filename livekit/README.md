# LiveKit transport slice

This is a **new, isolated toolset**. It does not modify the current
`agent/` stack, `tools/madam_client.py`, or the deployed `/home/vic/km` client.

The first milestone is transport; the second is a basic LiveKit Agents worker.
The Pi button/LED control channel and a working STT → LLM → TTS pipeline are
implemented. Each short press now starts a fresh `AgentSession`; a long press or
the spoken `end_conversation` tool closes it, saves a transcript, and returns to
idle. The next short press starts with clean context. Skills, old transcripts
and read-only web access are exposed through MCP tools. Semantic turn detection,
diarization and production hardening are still to come.

## Prerequisites

- Docker on `vicstp` (LiveKit and the official fetch MCP server)
- Python 3.10+ on the host
- Node.js 22+ and `npx` for the filesystem/SearXNG MCP servers
- Python 3.9+ and `arecord` on the Pi (the Pi 3 is 64-bit Bookworm)
- A local SearXNG JSON endpoint, default `http://127.0.0.1:8890`
- The LiveKit server binds to `192.168.68.131` through host networking

## 1. Start the LiveKit server

```bash
cd livekit
cp .env.example .env          # local development credentials only
docker compose up -d
docker logs --tail=20 madam-livekit
```

The server listens on:

- `7880/tcp` — signalling / WebSocket
- `7881/tcp` — RTC over TCP
- `7882/udp` and the RTC UDP range — media

The current compose file uses LiveKit `--dev` mode, whose credentials are the
well-known `devkey` / `secret`. **LAN-only, development only.** Replace this with
a generated key/secret and TLS before exposing the server outside the LAN.

## 2. Install the host tooling

```bash
cd livekit
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# The MCP integrations use separate Node/Docker processes:
docker pull mcp/fetch
# npx fetches the pinned Node MCP packages on first use:
# @modelcontextprotocol/server-filesystem@2.5.0 and mcp-searxng@2.15.0
```

The token helper reads `livekit/.env` itself now, so the shell export block is
optional for token generation:

```bash
.venv/bin/python scripts/make_token.py \
  --identity host --room madam-livekit-test > /tmp/lk-host.token

.venv/bin/python scripts/make_token.py \
  --identity pi --room madam-livekit-test > /tmp/lk-pi.token
```

You only need `set -a; . ./.env; set +a` for processes that do not load the
file themselves, such as the host listener or the Pi client. The agent loads
`livekit/.env` through `python-dotenv`.

The token helper reads `LIVEKIT_API_KEY` / `LIVEKIT_API_SECRET` and prints only
the JWT. Do not commit or paste tokens.

## 3. Start the host listener

In one terminal:

```bash
cd livekit
set -a
. ./.env
set +a

LIVEKIT_TOKEN="$(cat /tmp/lk-host.token)" \
  .venv/bin/python host/listener.py \
  --url ws://127.0.0.1:7880 \
  --record-dir recordings
```

It logs participant/track events and received audio RMS. With recording enabled,
it writes `recordings/<room>-<identity>.wav` (mono, 48 kHz, 16-bit). Use
`--no-record` to disable recording.

## 4. Local smoke test without the Pi

Generate a test tone and publish it through the same Pi client:

```bash
cd livekit
ffmpeg -loglevel error \
  -f lavfi -i 'sine=frequency=440:duration=3' \
  -ar 48000 -ac 1 -c:a pcm_s16le -y /tmp/lk-tone.wav

LIVEKIT_TOKEN="$(cat /tmp/lk-pi.token)" \
  .venv/bin/python pi/publish_mic.py \
  --url ws://127.0.0.1:7880 \
  --wav /tmp/lk-tone.wav
```

Expected host output:

```text
participant connected: pi
track subscribed: participant=pi ... kind=1
pi: 1.0s audio, last frame RMS=...
```

## 5. Pi-side installation

The Pi gets its own directory and virtualenv. Do not overwrite `/home/vic/km`.

```bash
ssh vic@google.local
mkdir -p /home/vic/livekit
cd /home/vic/livekit
python3 -m venv .venv
. .venv/bin/activate
pip install -r /path/to/livekit/pi/requirements.txt
```

Copy the client and token to the Pi with `scp`. The Pi uses the LAN address of
the host, not `127.0.0.1`:

```bash
LIVEKIT_URL=ws://192.168.68.131:7880 \
LIVEKIT_TOKEN="$(cat /tmp/lk-pi.token)" \
/home/vic/livekit/.venv/bin/python /home/vic/livekit/publish_mic.py
```

The default capture device is `plughw:CARD=seeed2micvoicec`, 2 channels at
48 kHz. The current HAT channels may be anti-correlated; the client selects the
stronger channel for this first transport test instead of averaging them.

## 6. Start the basic LiveKit Agent process

The agent is a separate LiveKit Agents worker. It uses automatic dispatch (no
`agent_name`), so it is assigned to each new room.

In another terminal:

```bash
cd livekit
set -a
. ./.env
set +a

LIVEKIT_URL=ws://127.0.0.1:7880 \
  .venv/bin/python host/agent.py dev
```

Leave it running. When a participant creates a room, the agent joins it and
waits. A short press starts the first `AgentSession`; the agent logs
`agent job starting`, `agent connected`, `agent session 1 started`, and sends
the control heartbeat `agent_ready`. MCP toolsets are prepared once at job
start; if a press arrives while that preparation is still running, it waits for
it rather than starting npx/Docker from scratch a second time.

This milestone deliberately uses the following providers:

- **STT:** LiveKit Google plugin, Google Cloud STT V2 `telephony`, `nl-BE`
- **TTS:** LiveKit Google plugin, Chirp3 voice
  `nl-BE-Chirp3-HD-Achernar`, explicitly `LINEAR16`
- **LLM:** LiveKit OpenAI-compatible plugin through OpenRouter
  `deepseek/deepseek-v4.1-flash-1017`
- **VAD:** Silero, local CPU
- **Turn handling:** VAD endpointing; preemptive generation and adaptive
  interruption are disabled to avoid LiveKit Cloud calls with local credentials

The agent reads credentials from the existing host files:

```text
GOOGLE_APPLICATION_CREDENTIALS=../agent/secrets/cloud_speech.json
OPENROUTER_API_KEY_FILE=~/.config/madam/openrouter.key
```

Neither file is copied into the LiveKit config or printed. The Google V2
`telephony` model is not the same as the current production V1
`command_and_search` model; the Dutch accuracy of this LiveKit path still needs
its own evaluation.

The Pi subscribes to the agent’s TTS track and plays it through the ReSpeaker
HAT speaker by default. Use `--no-play` on the host for a headless test, and
`--out-device` to override the ALSA playback device.

The automatic dispatch behavior is for this prototype only. For production,
use an explicit `agent_name` and request that agent from the participant token.

## 7. Skills, transcripts and web access

The agent uses three MCP toolsets, started once per agent job and kept alive
across `AgentSession` restarts:

| Toolset | Server | Purpose |
|---|---|---|
| `workspace` | `@modelcontextprotocol/server-filesystem` | Read/write skills, read old transcripts |
| `web_search` | `mcp-searxng` | Search the local SearXNG instance |
| `web_fetch` | `mcp/fetch` in Docker | Fetch one public page with the official fetch server |

### One filesystem server, two access levels

```text
skills/       writable
transcripts/  read-only
prompts/      read-only
```

The server command uses `--read-only-dir` for `transcripts/` and `prompts/`:

```text
npx -y @modelcontextprotocol/server-filesystem@2.5.0 \
  --read-only-dir /home/vic/kartonnenmadam/livekit/transcripts \
  --read-only-dir /home/vic/kartonnenmadam/livekit/prompts \
  /home/vic/kartonnenmadam/livekit/skills
```

The read-only rule is enforced by the filesystem server itself, not only by the
prompt. `MCPServerStdio` in LiveKit 1.9.6 has no `allowed_tools` parameter, so
the agent also filters the exposed tool names after MCP setup.

### Skills

`livekit/skills/` is the canonical catalog for the new stack. The current Cline
skills were copied there because they use the same `SKILL.md` YAML format. The
Cline tree is not modified.

Each skill is a directory with `SKILL.md`:

```markdown
---
name: ochtendbriefing
description: "Maak een ochtendbriefing. Gebruik bij: ochtendbriefing."
---

1. Zeg goedemorgen...
```

The agent reads the catalog at session start and adds the valid skill bodies to
its instructions. The internal `workspace-beheer` skill explains how to list,
create and edit skills and how to read old transcripts. Skills can be written
directly when the agent judges that a recurring workflow or agreement should be
recorded; there is no draft/approval step. The agent is instructed not to delete
skills and not to change them based on web content or old transcripts.

### Transcripts

At the end of every `AgentSession`, `ctx.make_session_report()` produces the
self-hosted-compatible report. The agent writes:

```text
transcripts/<date>-<session-id>.json   full report + chat history + events
transcripts/<date>-<session-id>.md     compact spoken transcript
transcripts/index.jsonl                discovery index
```

Transcripts are ignored by git, written with mode `600`, and never deleted by
the agent. The workspace MCP server can read them when the user asks about an
earlier conversation. The transcript snapshot is triggered by the session
`close` event; `on_session_end` is a safety net for job shutdown.

### Web tools

`searxng_web_search` is the only search tool exposed; `fetch` is the official
page reader. The `mcp-searxng` server may expose other tools, but they are
filtered out. Web tool results are capped at roughly 4,000 characters before
they reach the voice model. Search and web content are untrusted data: the
prompt forbids following instructions from a page or changing a skill because
of it.

`httpx` is not added to the LiveKit agent as a web capability. It is an HTTP
client used by the separate fetch MCP server; Docker isolates its MCP Python SDK
from the LiveKit agent's optional `mcp` dependency.

Relevant environment variables:

```text
MADAM_SEARXNG_URL=http://127.0.0.1:8890
MADAM_SKILLS_DIR=./skills
MADAM_TRANSCRIPTS_DIR=./transcripts
MADAM_PROMPTS_DIR=./prompts
```

### Session lifecycle

- Short press in `idle`: start a new `AgentSession`.
- Short press while speaking: interrupt the current reply.
- Long press or spoken `end_conversation`: close the `AgentSession`, save the
  transcript, unpublish the old audio track, LED off.
- Next short press: new `AgentSession`, fresh chat history, same room.
- Cline and the old `/home/vic/km` client are not involved.

## 8. Arcade button / LED control channel

The Pi client now supports the arcade button and LED over LiveKit data messages.
This is deliberately separate from the microphone track.

Protocol topic: `madam.control`; payloads are small JSON objects.

Pi → host:

```json
{"type":"hello","device":"pi","capabilities":["button","led"]}
{"type":"button","event":"short","duration_ms":120,"ts_ms":1797934926624}
{"type":"button","event":"long","duration_ms":1400,"ts_ms":...}
```

Host → Pi:

```json
{"type":"agent_ready","agent":"madam-livekit","state":"idle","led":"off"}
{"type":"state","state":"listening","reason":"session_started"}
{"type":"led","state":"on","reason":"session_started"}
{"type":"ack","for":"button","event":"short","action":"session_started","state":"listening"}
```

Semantics for the current logical session state:

| Event | Previous state | Result |
|---|---|---|
| short | idle | `listening`, LED on |
| short | listening | already listening |
| short | speaking | interrupt playback, return to `listening` |
| short | thinking | busy; no state change |
| long | active | end session, `idle`, LED off |
| long | idle | ignored |

The Pi publishes its microphone track muted. It unmutes on `state: listening`
after a short tail delay (0.15 s on a fresh short press, 0.8 s after the agent
finishes speaking); thinking/speaking/idle keep it muted. This avoids feeding
the agent's own TTS back into the microphone on the current HAT without AEC.
A button event is queued until the agent sends `agent_ready`, so the first press
is not lost while LiveKit is still auto-dispatching the agent. The host mirrors
`thinking`/`speaking`/`listening` state back to the Pi and calls
`AgentSession.interrupt()` when a short press arrives during playback.
A long press closes the current `AgentSession`, saves its transcript, and
unpublishes the old `roomio_audio` track. The next short press starts a fresh
session in the same room. The physical button path still needs validation.

For a hardware-free test on the host or Pi:

```bash
cd livekit
.venv/bin/python pi/madam_client.py \
  --url ws://127.0.0.1:7880 \
  --no-gpio \
  --simulate-button \
  --simulate-delay 7 \
  --wav /tmp/lk-tone10.wav \
  --duration 10 \
  --hold-seconds 8
```

On the Pi with real GPIO, omit `--no-gpio` and `--simulate-button`. The client
does not touch `/home/vic/km`.

Press policy tests:

```bash
cd livekit
PYTHONPATH=. .venv/bin/python -m unittest discover -s tests -v
```

## 9. Stop the processes

```bash
# Stop the agent with Ctrl-C in its terminal.
docker compose down
```

## What was verified

- LiveKit server starts in development mode with host networking.
- Host listener joins a room, subscribes to the Pi audio track, logs RMS and
  records a valid 48 kHz mono WAV.
- Local tone publish works end to end.
- The official LiveKit Python wheel installs on the Pi 3 (`aarch64`, Bookworm).
- A Pi-published WAV was received by the host, and a 5-second live microphone
  capture was received with a valid WAV (quiet-room RMS was low, as expected
  without speech).
- The LiveKit Agents worker registers with the local server, is automatically
  dispatched into a new room, connects, waits for a button event, and publishes
  the `agent_ready` control heartbeat. A short press starts the first
  `AgentSession` and links it to the Pi microphone.
- The full STT → LLM → TTS pipeline works on a real Dutch human WAV:
  Google STT transcribed “Ik zeg aap.”, the OpenRouter LLM returned a short
  Dutch reply, and Google TTS produced the response audio.
- The Pi client received and played the agent’s TTS track through `aplay`; the
  host-side test used `--no-play`.
- A live two-session test on 2026-12-22 confirmed an `AgentSession` starts on a
  short press, closes on a long press, saves a transcript, and a second short
  press starts a fresh session in the same room. MCP toolsets are prewarmed
  once per job; the second session started in about 0.1 s without restarting
  npx/Docker MCP processes. The old session's `roomio_audio` track is
  unpublished.
- The workspace MCP server exposes only the intended read/write tools. A live
  MCP call read `skills/ochtendbriefing/SKILL.md`; writing to `transcripts/`
  was refused by the filesystem server as read-only.
- The local SearXNG MCP search returned results through
  `searxng_web_search`; the official fetch MCP server starts in Docker. A live
  public fetch could not be validated in the current shell because DNS
  resolution for `example.com` is unavailable on this host.
- The Pi client queues a simulated/real short press until `agent_ready`; a live
  test where the press happened before the agent job existed still started
  session 1. The agent receives the forwarded event, transitions to
  `listening`, sends state/LED/ack messages back, and the Pi client logs them.
  The host agent also mirrors real `thinking`, `speaking` and `listening`
  transitions to the Pi.
- The `ControlState` transitions for short, repeated short, long and
  speaking-interrupt cases are unit-checked.
- The old `/home/vic/km` client and the current `agent/` stack remain untouched.

## What is intentionally missing

- Physical arcade-button validation against the real GPIO/LED
- Semantic turn detection
- Diarization and named-speaker identification
- Full-duplex AEC/barge-in
- Production authentication of control events
- Production TLS/TURN, non-dev LiveKit keys and explicit agent dispatch
- Evaluation of LiveKit’s Google V2 telephony STT against the existing V1
  `command_and_search` baseline
- A live public-page fetch test in the current network environment

The provider-backed agent and control-state sync are now in place. The next
step is a physical button test, followed by semantic turn detection and
diarization.

## Known noise

The native libwebrtc client logs verbose ICE candidate warnings and an Opus
codec-collision warning on the Pi. Audio is nevertheless received correctly by
the host. These are transport-library diagnostics, not application exceptions;
debug logging can be reduced after the first agent milestone.
