# Verified solutions

Concrete problems and fixes confirmed by tests or a live run. Do not present
these as hypotheses.

## MCP session manager is not listed

Symptom: Cline starts but the model cannot see `session-manager__*` tools.

Cause: the SDK rejected the flat config shape.

Fix: use the nested transport object, as in
`agent/cline/config/mcp-settings.example.json`:

```json
{
  "mcpServers": {
    "session-manager": {
      "transport": {
        "type": "stdio",
        "command": "node",
        "args": ["/app/dist/session-mcp.js"],
        "env": {"MADAM_INTERNAL_URL": "http://agent:8787"}
      }
    }
  }
}
```

The runtime file is `agent/cline/config/data/settings/cline_mcp_settings.json`
(ignored). The MCP child inherits `MADAM_INTERNAL_TOKEN`; do not put the token in
JSON. Validate with a stdio client or a live turn.

## Cline runtime survives an ended session

Fix: Python `AssistantService._close_cline()` calls the sidecar
`POST /v1/session/close`; the sidecar calls `cline.stop(canonical)`, deletes the
in-memory session/alias entries, abandons orphan events and rejects pending
questions. The transcript in SQLite is untouched. A healthy check is
`GET http://127.0.0.1:8790/health` inside `madam-cline` returning `sessions: 0`
after an ended session.

## Session title/summary is null after an agent-driven end

Cause: `session_end` marks the row before the final assistant reply is stored.

Fix: after storing the final messages, `handle_text()` calls
`AssistantRepository.finalize_metadata()`. It fills title from the first user
message and summary from the first question plus the last answer. Tests cover
the end signal in `agent/tests/test_sessions.py`.

## A stale session ID receives a second conversation

Fix: `handle_text()` checks the row status before replying. A non-active session
returns a short Dutch “already ended” reply with `session_ended=true` and does
not call Cline. The client starts a new session on the next press. The Python
`create_session()` also marks sessions idle for 30 minutes as `abandoned` and
closes their Cline runtimes.

## One-shot Pi text mode fails after a session ended

Cause: text/file modes reused the stored `game.json` ID even when it had ended.

Fix: `session_is_active()` checks the server before a one-shot call; if inactive
the client creates a new session. `--new-session` forces this explicitly.
Conversation mode always creates a new session per press.

## STT picks the wrong channel or hears silence

The ReSpeaker stereo capture can have anti-correlated channels. When channel
correlation is below 0.2, the Google STT provider selects the stronger channel
instead of blindly averaging/mixing. This was verified in the live voice path.

## VAD triggers on non-speech

A captured utterance that failed STT had spectral flatness around 0.37 versus
about 0.10 for speech. The WebRTC VAD (mode 3) plus noise calibration reduced
false triggers; the energy detector remains a fallback. Do not treat every
non-empty capture as speech.

## TTS reply is inaudible

Chirp3 can return a valid but extremely quiet take for very short text. TTS
output is peak-normalized, and near-silent cache entries are resynthesized
instead of replayed. Test coverage is in `agent/tests/test_tts_cache.py`.

## LiveKit MCP servers restart per press

Symptom: every short press paid the 6+ second npx/Docker startup cost because
`AgentSession` closes its toolsets on session shutdown.

Fix: `host/mcp_tools.py` wraps the MCP toolsets in `LongLivedMCPToolset`, whose
`aclose()` is a no-op. The job prepares them once and closes them in a job
shutdown callback. A live two-session test showed the second session starting in
about 0.1 s instead of repeating MCP setup.

## Filesystem MCP cannot filter stdio tools

Symptom: `MCPServerStdio` in LiveKit 1.9.6 has no `allowed_tools` parameter.

Fix: call `await toolset.setup()` and then `toolset.filter_tools(...)` before
passing the toolset to `AgentSession`. Protect paths at the server as well:
pass `--read-only-dir transcripts --read-only-dir prompts`, with `skills/`
writable. Verified that writing under `transcripts/` is refused by the official
filesystem server even if a write tool is exposed.

## First Pi press is lost during auto-dispatch

Symptom: the Pi connected and sent a short press before the agent job existed;
the agent never saw the data message.

Fix: the Pi waits for the `agent_ready` control message before sending queued
button events. The agent sends it at entrypoint and in response to `hello`.
Verified with a Pi client that pressed before the session started; the queued
short press then started session 1.

## LiveKit self-hosted transcripts

Use `ctx.make_session_report(session).to_dict()` in the `close` handler. It works
without LiveKit Cloud. `on_session_end` is a job-shutdown safety net. Pass
`record=False` so `RecorderIO` does not create unexpected audio files. Store
JSON/Markdown/index under `livekit/transcripts/`, mode 600, git-ignored.

```bash
cd agent
.venv/bin/python -m pytest -q          # 91 passing on 2026-12-21
docker compose build
docker compose up -d
```

TypeScript build:

```bash
cd agent/cline
npm run build
```

Do not print `.env` or credentials. For a session smoke test, read the token
from `agent/.env` in a shell variable and call the public API; the live
verification used `POST /v1/assistant/sessions`, `/v1/assistant` with “Tot ziens,
stop deze sessie.”, then `GET /v1/assistant/sessions/{id}`. Confirm
`session_ended=true`, `status=ended`, non-empty title/summary, and Cline
`sessions: 0`.
