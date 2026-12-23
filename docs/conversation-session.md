# Conversation session (server-owned lifecycle)

State: **implemented and deployed** (2026-12-21). Live end-to-end test: the
agent called the session MCP tool, the server archived the transcript, and the
Cline runtime was stopped. A live button/speaker test remains worthwhile.

## Behaviour

- A short press creates a **new server-owned session** via
  `POST /v1/assistant/sessions`; no client session ID is reused across presses.
- The arcade LED is on while the session is listening.
- At session start the client spends about 1 second calibrating the room
  noise floor; the LED turns on when listening actually begins.
- Speech is captured continuously and segmented on the Pi.
- Each completed utterance is sent to `/v1/assistant/turn`.
- While a Cline request is running, further utterances use
  `/v1/assistant/steer/turn`; the client does not start a competing turn.
- Microphone capture is paused while TTS plays. The current ReSpeaker HAT path
  has no AEC, so full-duplex barge-in is not enabled.
- A press during playback interrupts the reply.
- A short press while the agent is not speaking is ignored; it does not end the
  session.
- **The agent decides when to end.** If the user asks to stop, the agent calls
  `session-manager__session_end`; the server marks the session ended and the
  final turn carries `X-Madam-Session-Ended: true`. The Pi client plays the
  final reply and returns to tap-to-start.
- A local goodbye phrase list remains only as a safety fallback; it is no
  longer the primary mechanism.
- Ending a session **stops** the Cline runtime but never deletes the SQLite
  transcript. The archived session keeps title, summary, timestamps, status and
  messages.
- Sessions with no activity for 30 minutes are marked `abandoned` on the next
  session creation; their transcripts remain readable.
- Game mode is retired. Games are normal assistant requests and the agent owns
  their rules, state and tools.

## Front end

- Capture: `arecord` 48 kHz stereo, raw PCM, 20 ms frames.
- VAD: optional WebRTC VAD (mode 3) with a local energy fallback.
  Install on the Pi with
  `python3 -m pip install --user --break-system-packages webrtcvad-wheels`.
  Without that package the client still runs, using the energy fallback.
- Defaults: 80 ms minimum speech, 700 ms end silence, 300 ms pre-roll.
- Maximum utterance: 15 s.
- The production agent still performs the real STT and peak normalization.

## Configuration

```text
MADAM_VAD_MIN_SPEECH_MS=240
MADAM_VAD_END_SILENCE_MS=700
```

The conversation client uses a WebRTC VAD when available
(`webrtcvad-wheels`), otherwise an energy fallback. Each short press creates a
new server session. `--session-id` deliberately resumes a specific server
session; otherwise the old `~/.local/state/madam/game.json` id is not reused.
The server's 30-minute idle sweep is the only automatic session timeout.

## Server API and MCP

- `POST /v1/assistant/sessions` creates a session.
- `GET /v1/assistant/sessions?limit=&status=&q=` lists sessions.
- `GET /v1/assistant/sessions/{id}` reads the transcript and timestamps.
- `POST /v1/assistant/sessions/{id}/end` archives/closes a session.
- `/internal/sessions...` is the token-protected variant used by the Cline
  session MCP server.
- Cline gets `session-manager__session_list`,
  `session-manager__session_read` and `session-manager__session_end` through
  `cline/config/data/settings/cline_mcp_settings.json`.
- The sidecar injects the active session ID and current Brussels date/time into
  the Cline system prompt. The MCP tool sends the active ID explicitly and the
  Python API validates it.

## Not in Phase 1

- Server-side WebSocket/streaming pipeline.
- Semantic end-of-turn detection.
- Full-duplex AEC or microphone barge-in.
- Integration of LiveKit into this FastAPI/Cline session path.
- A **separate, isolated LiveKit stack** now exists under `livekit/` as a
  parallel experiment; it does not replace this FastAPI/Cline session path.
  See [`../livekit/README.md`](../livekit/README.md).

Those remain later phases, as described in the voice-agent feasibility notes.
