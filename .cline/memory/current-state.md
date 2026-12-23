# Current state — 2026-12-22

## Done and verified

- Server-owned conversation lifecycle with additive SQLite migration:
  `status`, `title`, `summary`, `ended_at`.
- Public session API (create/list/read/end) and token-protected internal API for
  the MCP server.
- Cline sidecar `POST /v1/session/close` calls `cline.stop`; transcript remains
  in SQLite.
- `session-manager` stdio MCP with `session_list`, `session_read`,
  `session_end`; nested `transport` config.
- Cline prompt injects current Brussels date/time and active session ID; basic
  compaction enabled with 12k recent tokens.
- Python replay guard for ended sessions; final metadata is filled after the
  final reply; stale active sessions are marked `abandoned` after 30 minutes.
- Pi client: new server session per press; structured
  `X-Madam-Session-Ended` handling; local goodbye fallback; text/file modes
  create a session if the stored one is inactive.
- VAD/STT/TTS fixes listed in `solutions.md`.
- Tests: **91 passing** (`cd agent && .venv/bin/python -m pytest -q`).
- LiveKit slice: **15 passing** (`cd livekit && PYTHONPATH=. .venv/bin/python -m unittest discover -s tests -v`).
- Both Docker images build; TS `npm run build` passes.
- Live end-to-end test passed: agent called the MCP tool, session archived, Cline
  `sessions: 0`. Example archived result:
  `status=ended`, title from the first question, summary combining first
  question and final answer.
- Pi client deployed and hash-matched:
  `d3401ad6f11ddb2c424f1b7fcbff9ec67f45c637232120ae6cc5f79b9ee9950e`.
  Pi `--text help` smoke test passed.

## Working tree

The complete literal session report is
`VERSLAG-2026-11-30-kartonnen-madam.md`, generated from
`~/.cline/data/sessions/1796076868257_ifalr/1796076868257_ifalr.messages.json`.
The earlier `VERSLAG-2026-12-21-spraaksessie-levenscyclus.md` is a partial
report and links to the complete one.

As of this report the implementation changes are **uncommitted**. Last commit is
`a31a453 first games in skills, still using arcade button`. Tracked changes
include server, sidecar, Pi client, docs and tests; new files include
`agent/cline/src/session-mcp.ts`, `agent/cline/config/mcp-settings.example.json`,
`agent/tests/test_sessions.py`, `agent/tests/test_madam_client.py` and
`docs/conversation-session.md`. `agent/tests/test_tts_cache.py` already existed
before this change set; it was extended earlier, not newly added.

Do not commit `agent/.env`, `agent/secrets/`, runtime SQLite, Cline `config/data`,
or Pi tokens. Commit only when the user asks.

## LiveKit transport slice (new, isolated)

A separate `livekit/` directory contains a self-hosted LiveKit server, a
provider-backed LiveKit Agents worker, host listener and a Pi WebRTC client. It
deliberately does not touch `agent/` or `/home/vic/km`; see
[`livekit/README.md`](../../livekit/README.md).

The LiveKit room is now the device connection, while **each short press creates
a fresh `AgentSession`**. A long press calls `session.aclose()`; the spoken
`end_conversation` tool calls a graceful `session.shutdown()`. Both close the
session, save a transcript and return the Pi to idle. A second short press
starts a new session in the same room with clean chat history. Verified live on
2026-12-22 with two sequential sessions and with the Pi client queueing its first
button event until `agent_ready`, so the auto-dispatch startup race does not lose
the press.

One workspace MCP server exposes writable `livekit/skills/` and read-only
`livekit/transcripts/` + `livekit/prompts/`. The official filesystem server
enforces the read-only roots; LiveKit-side tool filtering keeps only the intended
read/write/list tools. The Cline skills were copied into `livekit/skills/` and
are loaded into the agent prompt; `workspace-beheer` documents direct skill
editing and transcript reading. MCP servers are prepared once per job and kept
alive across `AgentSession` restarts; setup is parallel and took about 2.4 s on
the host.

Session reports use `ctx.make_session_report()` (self-hosted compatible) and are
written as JSON, compact Markdown and `index.jsonl` with mode 600. Audio recording
is explicitly disabled (`record=False`); transcripts live under
`livekit/transcripts/` (git-ignored) and are never deleted by the agent.

Web access uses `mcp-searxng` (search only) against the local SearXNG service at
`http://127.0.0.1:8890`, plus the official `mcp/fetch` Docker image for one URL.
The fetch MCP server starts and lists its `fetch` tool; a live public fetch was
blocked by DNS in the current shell. Physical arcade-button validation and
semantic turn detection/diarization remain. The Pi keeps its microphone muted
until `state: listening` and a short tail delay after TTS.

## Live environment

- Agent: `madam-agent`, image `agent-agent`, `192.168.68.131:8787`.
- Sidecar: `madam-cline`, image `agent-cline-agent`, internal port 8790.
- Runtime config on host:
  `agent/cline/config/data/settings/cline_mcp_settings.json` (ignored).
  On a fresh deployment copy `mcp-settings.example.json` there.
- Pi: `vic@google.local`, client `/home/vic/km/madam_client.py`, env
  `/home/vic/km/madam.env`.
- Smoke tests created several ended/active test sessions in the live SQLite
  archive; they are harmless and remain readable.

## Known limits / next

1. Do a real arcade-button + speaker conversation in a normal room. The server,
   MCP and client paths are live, but the physical end-to-end session still
   deserves a user test.
2. Decide whether to support explicitly resuming an ended session; currently
   only active `--session-id` resume works.
3. Optionally add date filters (`since`/`until`) to session list; the agent can
   already use the dated list and full transcript.
4. Consider a background idle sweeper instead of cleanup only on session
   creation.
5. Existing roadmap: host UFW/sleep hardening, router DHCP reservations, then
   M7 VPS migration.
