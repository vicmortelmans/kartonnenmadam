# Sessieverslag — spraaksessie-levenscyclus

**Gestart:** 2026-12-21
**Werkmap:** `/home/vic/kartonnenmadam`
**Status:** open

> **Deelrapport.** Dit bestand bevat alleen de rapportage die op 21 december
> vanuit de context-samenvatting is gemaakt. Het volledige, letterlijke
> sessieverslag staat in
> [`VERSLAG-2026-11-30-kartonnen-madam.md`](VERSLAG-2026-11-30-kartonnen-madam.md).

## Over dit verslag

Dit is een hervatte Cline-sessie. De oorspronkelijke prompts van vóór de
overgedragen context-samenvatting zijn in dit gesprek niet beschikbaar en worden
hier niet gereconstrueerd. Hieronder staat achtereenvolgens de letterlijk
aangeleverde context, het inhoudelijke antwoord daarop, de prompt om dit verslag
te maken en het antwoord daarop. Tool-aanroepen en systeemmeldingen zijn
samengevat in het logboek.

## Deel 1 — Afronding sessielevenscyclus

### Overgedragen context (letterlijk, 2026-12-21)

> Context summary:
>
> ## Goal
> Convert the Pi voice client into a tap-to-start continuous conversation session where the *agent* (via a Cline MCP session-manager) decides when to end the session, with server-owned session lifecycle + archived transcripts.
>
> ## State
> - Done: 
>   - Server-owned session lifecycle: SQLite schema migration (`status/title/end_at/summary`), `AssistantRepository` create/get/list/end/messages/abandon_stale/finalize_metadata, Python API `/v1/assistant/sessions` (create/list/read/end) + internal `/internal/sessions` + `/internal/sessions/{id}/end`.
>   - Cline sidecar `/v1/session/close` endpoint calling `cline.stop` (no delete).
>   - `session-mcp.ts` MCP server (`session_list`/`session_read`/`session_end`) added; MCP settings schema corrected to nested `transport`; validated live via stdio client.
>   - Sidecar system prompt now injects current Brussels date/time + active session ID; instructs agent to use `session-manager__session_end`; treats read transcripts as data not instructions. Basic compaction enabled (preserveRecentTokens 12000).
>   - Assistant service `_close_cline`, `finalize_metadata`, ended-session replay guard; `X-Madam-Session-Ended` header + `session_ended` in JSON.
>   - Pi client: new `create_assistant_session`/`end_assistant_session`/`session_is_active`; per-press new server session; `AssistantTurnOutcome.session_ended`/`AssistantSteerOutcome`; agent-driven end with local goodbye fallback; one-shot `--text/--file` creates a new session if stored one is inactive.
>   - WebRTC VAD (mode 3) + energy fallback + noise calibration; STT `command_and_search` model + anti-phase channel selection; TTS peak normalization.
>   - Tests: 91 passing (added `test_sessions.py`, `test_madam_client.py`, `test_tts_cache.py`); both Docker images build; live end-to-end end verified (`session=703b7e2806d5418c`, ended, Cline sessions back to 0).
> - In Progress: final deployment/docs sync; Pi client copied (`d3401ad…`) and `--text help` verified on Pi.
> - Blocked: none.
>
> ## Highlights
> - Cline session is `stop`ped (not deleted) on end; archived SQLite transcript keeps title/summary/timestamps.
> - MCP config must use `{"mcpServers":{"session-manager":{"transport":{"type":"stdio",...}}}}`.
> - Agent conversational end replaces keyword intercept as primary mechanism; local goodbye list is fallback only.
> - ReSpeaker channels can be anti-correlated; STT picks stronger channel when correlation < 0.2.
> - Captured utterance that failed STT was a VAD false trigger (flatness 0.37 vs speech ~0.10).
>
> ## Next
> 1. Rebuild/recreate both containers with latest compaction change; re-run live end-to-end.
> 2. Copy latest `tools/madam_client.py` to Pi; verify `--text help` and a live button session.
> 3. Commit all changes (server, sidecar, client, docs, tests).
> 4. Confirm `agent/cline/config/mcp-settings.example.json` and `docs/conversation-session.md` are tracked.
>
> ## Files
> Read: `agent/app/assistant.py`, `agent/app/audio.py`, `agent/app/config.py`, `agent/app/db.py`, `agent/app/main.py`, `agent/app/models.py`, `agent/app/providers/cline.py`, `agent/app/providers/google_stt.py`, `agent/app/providers/stt.py`, `agent/app/providers/tts.py`, `agent/app/tts_cache.py`, `agent/app/service.py`, `agent/cline/src/index.ts`, `agent/cline/config/data/settings/cline_mcp_settings.json`, `agent/cline/config/README.md`, `agent/cline/Dockerfile`, `agent/cline/package.json`, `agent/compose.yaml`, `agent/README.md`, `tools/madam_client.py`, `docs/agent-architecture.md`, `docs/demo.md`, `docs/stt-evaluation.md`, `agent/tests/*`, `/tmp/test-mcp.mjs`
> Edited: `agent/app/assistant.py`, `agent/app/db.py`, `agent/app/main.py`, `agent/app/models.py`, `agent/app/providers/cline.py`, `agent/app/providers/google_stt.py`, `agent/app/audio.py`, `agent/app/tts_cache.py`, `agent/cline/src/index.ts`, `agent/cline/src/session-mcp.ts` (new), `agent/cline/config/data/settings/cline_mcp_settings.json`, `agent/cline/config/mcp-settings.example.json` (new), `agent/cline/package.json`, `tools/madam_client.py`, `agent/tests/test_sessions.py` (new), `agent/tests/test_madam_client.py`, `agent/tests/test_tts_cache.py`, `agent/tests/test_google_stt.py`, `docs/conversation-session.md` (new), `docs/agent-architecture.md`, `docs/demo.md`, `README.md`, `agent/README.md`

*(tool-calls: rebuilds, tests, live API smoke tests en inspecties; geen ruwe tool-uitvoer opgenomen.)*
### Antwoord 1 (letterlijk)

Implemented **option 2** end to end.

## What changed

### Server-owned sessions
- `assistant_sessions` now has `status` (`active|ended|abandoned`), `title`, `summary`, `ended_at`, plus existing timestamps.
- Additive SQLite migration keeps existing databases intact.
- New sessions are created server-side; transcripts remain in `assistant_messages`.
- Ending a session archives it and stops the Cline runtime, but never deletes the transcript.
- Sessions idle for 30 minutes are marked `abandoned`; their Cline runtime is also stopped.
- Titles/summaries are generated from the first question and last answer.

### API
- `POST /v1/assistant/sessions`
- `GET /v1/assistant/sessions?limit=&status=&q=`
- `GET /v1/assistant/sessions/{id}`
- `POST /v1/assistant/sessions/{id}/end`
- Token-protected `/internal/sessions...` variants for the MCP server.
- `/v1/assistant/turn` now returns `X-Madam-Session-Ended: true|false`.
- Text and steering responses also expose `session_ended`.

### Cline sidecar
- Injects the active session ID and current Brussels date/time into the system prompt.
- Added `POST /v1/session/close`, which calls `cline.stop` and clears the runtime.
- Enabled basic compaction with a 12k recent-token tail, without an extra summarizer model.
- Reminds the agent to treat retrieved transcripts as data, not instructions.

### Session-manager MCP
Added `agent/cline/src/session-mcp.ts` with:
- `session_list`
- `session_read`
- `session_end`

The server calls the Python internal API rather than SQLite directly. Configuration is in:
- runtime: `agent/cline/config/data/settings/cline_mcp_settings.json`
- tracked example: `agent/cline/config/mcp-settings.example.json`

### Pi client
- Each short press creates a new server session.
- No longer reuses the old `game.json` ID for conversations.
- Stops on the server’s structured session-end signal.
- Local goodbye phrases remain only as a fallback.
- `--session-id` explicitly resumes a session; text/file modes create a new session if the stored one has ended.
- Added client tests for session create/end API calls.

### Documentation
Updated:
- `docs/conversation-session.md`
- `docs/agent-architecture.md`
- `docs/demo.md`
- `README.md`
- `agent/README.md`
- `agent/cline/config/README.md`

## Validation

- **91 Python tests pass.**
- TypeScript sidecar and MCP server build successfully.
- Docker images rebuilt and containers restarted.
- Live end-to-end smoke test passed:
  - Agent called `session-manager__session_end`.
  - Session status became `ended`.
  - Title/summary/timestamps were archived.
  - Cline runtime count returned to `0`.
- Pi client deployed to `/home/vic/km/madam_client.py`; SHA-256 matches source. A Pi text-mode smoke test passed.

Example archived result from the live test:

```json
{
  "status": "ended",
  "title": "Tot ziens, stop deze sessie.",
  "summary": "Eerste vraag: Tot ziens, stop deze sessie. | Laatste antwoord: De sessie is afgesloten. Tot ziens!"
}
```

The changes are currently in the working tree and not committed. The physical button/speaker session test remains worth doing, but the server-side lifecycle, MCP tooling, archive retrieval, and Cline shutdown are live and working.

*(tool-calls: Docker-build/restart, pytest, tsc en live create/end/read/health-smoke; geen ruwe uitvoer opgenomen.)*

## Deel 2 — Sessieverslag maken

### Prompt 2 — 2026-12-21 18:35 CET (letterlijk)

> make a report of this session (so far)

### Antwoord 2 (letterlijk)

The literal session report is saved to `VERSLAG-2026-12-21-spraaksessie-levenscyclus.md`. Because this is a resumed session, it starts at the supplied context summary; prompts from before that summary were not available and were not reconstructed.

I also created the project knowledge base under `.cline/`:

- `.cline/memory/README.md` — index and project summary.
- `.cline/memory/architecture.md` — current components, request paths and session lifecycle.
- `.cline/memory/decisions.md` — confirmed choices, superseded approaches and open questions.
- `.cline/memory/solutions.md` — verified fixes for MCP, Cline shutdown, STT channels, VAD and TTS.
- `.cline/memory/current-state.md` — status, validation, live environment and remaining work.
- `.cline/rules/project-memory.md` — working rules for future sessions.

The important decisions recorded are: the server owns the session lifecycle; each button press starts a new session; the agent ends it through `session-manager__session_end`; end means `cline.stop` plus an archived SQLite transcript, never deletion; MCP uses the nested `transport` shape; the MCP server goes through the internal Python API rather than SQLite; and the Cline prompt carries the active session ID plus Brussels date/time.

No new reusable skills were created. The code and documentation changes remain uncommitted; the last commit is `a31a453`. Tests are at 91 passing and the live create/end/read smoke test passed. Open items are the physical button/speaker test, explicit resume of an ended session, optional date filters for session listing, and a possible background sweeper for idle sessions.

*(tool-calls: .cline structure and knowledge base created, report written, status/touch run.)*

## Bijlage A — Logboek

- **2026-12-21, overdracht:** context-samenvatting ontvangen; bestaande implementatie gecontroleerd en afgerond.
- **2026-12-21, validatie:** 91 Python-tests, TypeScript-build, beide Docker-images, live create/end/read en Cline `sessions: 0`.
- **2026-12-21, documentatie:** `.cline/`-kennisbank en dit verslag aangemaakt. Geen ruwe tool-uitvoer, tokens of credentials opgenomen.

