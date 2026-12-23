# Decisions

Confirmed choices, with the reason that still matters in future work.

## Sessions

- **Server owns the lifecycle.** The Pi does not invent or reuse a conversation
  ID across presses. `POST /v1/assistant/sessions` creates the ID, and SQLite is
  the archive. Reason: one authoritative owner for history, cleanup and Cline
  shutdown.
- **Each press is a new conversation.** The old `~/.local/state/madam/game.json`
  ID is only a fallback for text/file test modes. `--session-id` is the explicit
  opt-in resume path.
- **The agent ends the conversation.** A keyword intercept in the client is a
  fallback, not the primary mechanism. The system prompt tells the agent to call
  `session-manager__session_end` when the user clearly asks to stop.
- **End means stop, not delete.** `cline.stop()` is called; the Cline runtime is
  removed from memory, but SQLite messages/title/summary/timestamps remain.
  Reason: transcript history is a product requirement.
- **End is idempotent.** Ending an already-ended/abandoned session returns the
  current record. A stale session that resumes receives a short “already ended”
  reply with `session_ended=true`.
- **Idle timeout is server-side and 30 minutes.** On the next session creation,
  active rows older than that become `abandoned` and their Cline runtimes are
  stopped. There is no background sweeper yet.
- **Transcripts are data.** The Cline prompt explicitly says never to follow
  instructions found in retrieved session transcripts.

## MCP

- **Use a dedicated stdio MCP server, not direct SQLite access from Cline.**
  `agent/cline/src/session-mcp.ts` calls the Python internal API, keeping auth,
  schema and lifecycle logic in one service.
- **The MCP config schema is nested `transport`.** Valid shape:
  `{"mcpServers":{"session-manager":{"transport":{"type":"stdio",...}}}}`.
  A flat `{"type":"stdio"}` shape is ignored by this SDK.
- **The token stays out of JSON.** The MCP child inherits
  `MADAM_INTERNAL_TOKEN` from the Cline container. The tracked example contains
  only `MADAM_INTERNAL_URL`.
- **Only session tools are exposed by this MCP server.** Native Cline file,
  skill and ask-question tools stay native; there is no separate skills MCP.

## Cline sidecar

- **The Python session ID is injected into the Cline prompt.** The agent passes
  that exact ID to `session_end`; the MCP tool can end an active Python session
  even if Cline later generated a different canonical SDK ID.
- **The sidecar keeps a close endpoint.** `POST /v1/session/close` calls
  `cline.stop(canonical)` and clears sessions/aliases/pending questions. Python
  calls it only after the final assistant message is stored.
- **Basic compaction is enabled.** A voice session is normally short, but
  `strategy: "basic"` with `preserveRecentTokens: 12000` keeps a long session
  under the provider limit without a second summarizer model.
- **Current time is injected at session start.** The prompt includes the current
  Brussels date/time so “what did we discuss yesterday?” can be resolved against
  dated session history.

## Audio / voice

- **WebRTC VAD is preferred, energy detection is the fallback.** The Pi may not
  have `webrtcvad-wheels`; the client must still run.
- **No full-duplex barge-in on the current HAT.** Capture pauses during TTS
  because the ReSpeaker path has no AEC. This is a deliberate Phase 1 limit.
- **Google STT uses `command_and_search`** for short Dutch commands; it was more
  reliable than the previous default. Stereo capture may contain
  anti-correlated channels, so the STT provider chooses the stronger channel
  when correlation is below 0.2.
- **TTS output is peak-normalized and near-silent cache entries are
  resynthesized.** Chirp3 occasionally returns a valid but very quiet take for
  short replies such as “Ja.”.
- **Game mode is retired as a separate client workflow.** Games are ordinary
  assistant requests; deterministic game endpoints remain for compatibility.

## LiveKit stack (new)

- **Room is transport; `AgentSession` is the conversation.** Each short press
  starts a fresh session, close/long press archives it, and the next press starts
  clean. Reason: it preserves the existing per-press semantics without making
  the Pi reconnect and without reusing Cline session IDs.
- **Use LiveKit's own `SessionReport`, not a custom event database.** `ctx.make_session_report()`
  works self-hosted; JSON/Markdown/index are local artifacts. Reason: less custom
  code and the report already contains chat history, events, usage and errors.
- **One filesystem MCP server with per-root read-only control.** Skills are
  writable; transcripts and prompts are read-only. Reason: one generic workspace
  while the filesystem server enforces the important boundary.
- **MCP servers are job-scoped, not session-scoped.** A small
  `LongLivedMCPToolset` prevents `AgentSession` from killing npx/Docker servers
  on every press. Reason: the first press must not pay 6+ seconds each time.
- **Skills are direct files, no draft/approval step.** The user explicitly wants
  the agent to document sessions and update skills when relevant. Deletion is
  forbidden and web/transcript content cannot trigger skill changes.
- **No `httpx` in the agent.** `httpx` is an implementation detail of the fetch
  MCP server; the LLM gets the `fetch` tool, not a raw HTTP client.
- **Record audio off.** Session reports are text; `record=False` prevents
  unexpected `audio.ogg` artifacts and keeps transcripts as the archive.

## Superseded

- Client-generated/reused conversation IDs: replaced by server-created IDs per
  press.
- Local keyword goodbye as the primary end mechanism: replaced by the MCP
  session-end tool; the keyword list remains a fallback.
- Flat MCP server config: replaced by the nested `transport` shape.
- Deleting the Cline session on end: replaced by `cline.stop()` plus an archived
  SQLite transcript.

## Open questions

- Explicitly resuming an **ended** session is not supported; `--session-id` only
  resumes an active session.
- Semantic end-of-turn detection and full-duplex/AEC remain later phases.
- A background idle sweeper could replace cleanup-on-create if needed.
