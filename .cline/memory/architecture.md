# Architecture — current shape

Status: 2026-12-22. This is an orientation summary; the detailed references are
[`docs/agent-architecture.md`](../../docs/agent-architecture.md),
[`docs/conversation-session.md`](../../docs/conversation-session.md) and
[`agent/README.md`](../../agent/README.md).

## Runtime

```text
Pi (button GPIO27, LED GPIO22, ReSpeaker HAT)
  │  HTTP on the LAN; no provider keys, no inbound ports
  ▼
FastAPI agent (Docker, vicstp 192.168.68.131:8787)
  ├─ Google Cloud STT nl-BE + Google Chirp3 HD TTS
  ├─ SQLite: games, assistant_sessions, assistant_messages, tts_cache, speakers
  ├─ deterministic time/date/help/repeat and legacy word game
  └─ Cline sidecar client
        │
        ▼
Node Cline SDK sidecar (Docker, service cline-agent, port 8790)
  ├─ native skills/read_files/editor
  ├─ web_search/fetch_page through the Python internal bridge
  └─ session-manager MCP (stdio child process)
        │
        ▼
Python internal session API /internal/sessions
```

Compose services are `agent` and `cline-agent` (`agent/compose.yaml`). The agent
binds only `192.168.68.131:8787`; the sidecar is internal. Runtime data is
host-mounted: `agent/data` (`/data`), `agent/cline/config` (`/config`), and
`agent/workspace` (`/workspace`).

## Session lifecycle

1. A short press calls `POST /v1/assistant/sessions`; the server creates an
   `active` row with a short random ID.
2. The Pi sends each detected utterance to `/v1/assistant/turn` with that
   `session_id`. The server stores user and assistant messages.
3. The Cline system prompt contains the active Python session ID. If the user
   clearly asks to stop, the agent calls
   `session-manager__session_end(session_id)`.
4. The MCP server calls `POST /internal/sessions/{id}/end`. The row becomes
   `ended`; title/summary are filled from the first user message and the last
   assistant message.
5. After the final reply is stored, Python calls the sidecar
   `POST /v1/session/close`, which calls `cline.stop(canonical_id)` and removes
   the in-memory runtime state. Transcripts stay in SQLite.
6. A new press creates a new session. Active sessions idle for 30 minutes are
   marked `abandoned` during session creation; their Cline runtimes are also
   stopped.

Ended sessions reject further turns with a Dutch message and
`session_ended=true`. The voice endpoint exposes
`X-Madam-Session-Ended: true|false`.

## Storage

`assistant_sessions`:

```text
id, created_at, updated_at, ended_at,
status (active|ended|abandoned), title, summary
```

`assistant_messages`:

```text
id, session_id, role, text, created_at
```

The migration in `Database.init()` is additive (`PRAGMA table_info` +
`ALTER TABLE`), so databases created before the lifecycle columns keep working.
Raw audio is not stored.

## API surface

Public, bearer-token protected unless noted:

- `POST /v1/assistant`, `/v1/assistant/turn`
- `POST /v1/assistant/steer`, `/v1/assistant/steer/turn`
- `POST/GET /v1/assistant/sessions`
- `GET /v1/assistant/sessions/{id}`
- `POST /v1/assistant/sessions/{id}/end`
- `GET /v1/health` (no auth)

Internal, `X-Madam-Internal: $MADAM_INTERNAL_TOKEN`:

- `GET /internal/sessions`
- `GET /internal/sessions/{id}`
- `POST /internal/sessions/{id}/end`
- `/internal/tools/*` for the Cline web bridge

## Live transport experiment

An optional, isolated LiveKit WebRTC stack lives under `livekit/` (server, host
listener, Pi publisher, provider-backed Agents worker and workspace MCP tools).
It uses Google STT V2/TTS, OpenRouter via the OpenAI plugin, Silero VAD and a
`madam.control` button/LED channel. The LiveKit room is the device connection;
each short press starts a fresh `AgentSession`, and long/verbal close archives a
self-hosted `SessionReport` under `livekit/transcripts/`. Skills and old
transcripts are exposed through one filesystem MCP server (skills writable,
transcripts/prompts read-only); web search uses SearXNG MCP and page fetch uses
the official Docker fetch server. It is not connected to the current
FastAPI/Cline agent and does not modify `/home/vic/km`; see
`livekit/README.md`.

## Pi client

`tools/madam_client.py`, deployed at `/home/vic/km/madam_client.py`.

- Each press starts a new server session; `--session-id` is the explicit resume
  path.
- Continuous capture with optional WebRTC VAD mode 3, energy fallback and noise
  calibration; 20 ms frames; default 700 ms end silence, 240 ms minimum speech.
- Capture pauses during TTS because the HAT path has no AEC. A press during
  playback interrupts; a press while idle is ignored.
- While Cline is running, further speech goes through
  `/v1/assistant/steer/turn` rather than starting a competing turn.
- The local goodbye list is only a fallback; the server signal is primary.

## Model / prompt

The sidecar uses OpenRouter `deepseek/deepseek-v4.1-flash-1017` by default,
Cline native skills and bounded web tools. It injects the current Brussels
date/time and active session ID. Basic compaction is enabled with
`preserveRecentTokens: 12000`; there is no separate summarizer model. Retrieved
transcripts are explicitly treated as data, not instructions.
