# Agent architecture (M0–M6)

Status 2026-12-22: **M0–M6 implemented** in `agent/` and on the Pi.  A separate
isolated LiveKit stack under `livekit/` is a parallel experiment and does not
replace this FastAPI/Cline path; see `livekit/README.md`.  The agent
runs on the LAN host `vicstp` at `http://192.168.68.131:8787`; the Pi has a
tap-to-start continuous conversation client.  Groq interprets free-form text via
validated tools; the deterministic engine owns legacy game legality and scores.
M3 adds Google Cloud STT with a Groq fallback, Google Chirp3-HD Dutch TTS, a
disk-backed TTS cache and `POST /v1/turn` (WAV in → WAV out).  M4 adds local
WeSpeaker speaker enrollment/identification with explicit consent and deletion.
M5 adds the Pi conversation client.  M6 covers LAN hardening: rotated token,
LAN-only port binding, backup schedule, and host-hardening scripts (UFW/sleep
need host sudo; static DHCP reservations need the router).

## Hosts

| Role | Now | Later |
|---|---|---|
| Audio terminal | Raspberry Pi 3 B + ReSpeaker V2 | same |
| Agent | `vicstp` 192.168.68.131:8787, Docker | small VPS (Hetzner CX22 class) |
| LLM | Groq `openai/gpt-oss-20b` (default), `gpt-oss-120b` (quality) | same, provider-agnostic |
| STT | Google Cloud STT `nl-BE` (production) | Groq Whisper fallback |
| TTS | Google Chirp3-HD `nl-BE` (`...-Achernar`) | Piper fallback |
| Speaker ID | local sherpa-onnx/WeSpeaker VoxCeleb ResNet34 | same |

The Pi never holds provider keys and needs no inbound ports.  The agent holds
the credentials, game state and memory.

## Components

```
Pi (button/LED, mic/speaker, later PTT)
   │ HTTPS/WSS (LAN now, TLS later)
   ▼
FastAPI agent (Docker, port 8787)
   ├─ game engine + versioned rules
   ├─ SQLite: games, turns, scores, players, voice profiles, tts cache
   ├─ provider clients: Groq LLM/STT, Google TTS, local speaker embeddings
   ├─ WAV validation, TTS cache (/data/tts)
   ├─ speaker enrollment/identification (M4)
   └─ admin/health endpoints
```

## API

* `GET /v1/health` (no auth)
* `POST /v1/games` → create a game
* `GET /v1/games/{id}` → current state + narration
* `POST /v1/games/{id}/actions` → submit a word / pass / end
* `POST /v1/agent` → text-only loop: a single word, `pas`, `status`, `stop`,
  `help`
* `POST /v1/turn` → multipart WAV + optional `game_id`, `player_id`,
  `language`; returns `audio/wav` with percent-encoded `X-Madam-Transcript`
  and `X-Madam-Reply` headers, plus `X-Madam-Game-Id` and
  `X-Madam-TTS-Cache: hit|miss`.
* `POST /v1/speakers/enroll` → WAV + `player_id`, optional `name`, required
  `consent=true`; stores only a 256-D embedding.
* `POST /v1/speakers/identify` → WAV; returns the best consented match above
  threshold (or `matched: false`).
* `GET /v1/speakers` → profile metadata, never embeddings.
* `DELETE /v1/speakers/{player_id}` → delete that player's voice profile(s).

Auth: `Authorization: Bearer $MADAM_DEVICE_TOKEN` on everything except health.
If the token is empty, auth is disabled (local dev only).

### `/v1/turn`

```bash
curl -sS -D /tmp/madam.headers \
  -H "Authorization: Bearer $MADAM_DEVICE_TOKEN" \
  -F file=@turn.wav \
  -F game_id="$GAME_ID" -F player_id=p1 \
  -o /tmp/madam-reply.wav \
  http://192.168.68.131:8787/v1/turn
```

* Input: 16-bit PCM WAV, mono or stereo, 8–48 kHz, 0.2–30 s (max 15 MB).
* STT: Google Cloud STT `nl-BE` by default, using the
  `command_and_search` model; `STT_PROVIDER=groq` selects Whisper
  (`whisper-large-v3`), which strips the language to `nl`.
* Agent: deterministic game semantics; the existing LLM path is used for
  free-form text.
* TTS: Google Chirp3-HD `nl-BE`, `LINEAR16` 24 kHz, cached by text+voice hash
  under `MADAM_TTS_CACHE_DIR` (`/data/tts`). TTS peaks are normalized because
  Chirp3 occasionally returns a valid but extremely quiet take for very short
  replies such as “Ja.”; near-silent cache entries are resynthesized.
* Errors: `400` bad/empty WAV, `401` auth, `404` unknown game, `413` too large,
  `422` no speech, `502` provider failure, `503` STT/TTS not configured.

### `/v1/assistant` and `/v1/assistant/turn`

Separate general-assistant mode alongside the deterministic game:

* `POST /v1/assistant` takes `{text, session_id?, player_id?}`.
* `POST /v1/assistant/sessions` creates a server-owned session;
  `GET /v1/assistant/sessions` lists recent sessions and
  `GET /v1/assistant/sessions/{id}` returns transcript plus timestamps.
  `POST /v1/assistant/sessions/{id}/end` archives and closes a session.
* `POST /v1/assistant/turn` takes a WAV and returns a WAV, with
  `X-Madam-Session-Id`, `X-Madam-Session-Ended`, `X-Madam-Transcript`,
  `X-Madam-Reply`, and TTS cache headers.
* `POST /v1/assistant/steer` takes `{text, session_id}` and forwards text to the
  active Cline run as a `delivery: "steer"` message.
* `POST /v1/assistant/steer/turn` takes a WAV plus `session_id`, transcribes it,
  and forwards the text as steering input. It returns JSON with the transcript,
  `accepted: true` and `session_ended`.
* Sessions and messages are persisted in SQLite (`assistant_sessions`,
  `assistant_messages`); raw audio is not stored. `assistant_sessions` carries
  status (`active|ended|abandoned`), title, summary, ended/updated timestamps.
  Ending stops Cline but never deletes the transcript.
* The Cline session manager MCP server provides `session_list`, `session_read`
  and `session_end`; it calls the token-protected `/internal/sessions` API
  rather than SQLite directly. The active session ID is injected into Cline's
  system prompt, so the agent can end naturally and can read earlier dated
  conversations.
* Deterministic first tools: time, date, help, repeat, stop.
* Read-only web tools: local SearXNG `web_search` and bounded public-page
  `fetch_page`; sources are returned in text responses. Web content is treated
  as untrusted data and cannot trigger tools or actions. If a page blocks
  direct fetching (e.g. 403 or a DPG consent gate), the assistant falls back
  to a site/search lookup or the site's RSS/Atom feed and reports the retrieved
  headlines rather than claiming it has no web.
* The assistant system prompt explicitly states that web access exists. If a
  web request arrives but the model selects no tool, the runtime performs a
  bounded search when a topic can be extracted, and replaces a “no internet”
  denial with a request for the topic or URL.
* Some providers return a textual ``<tool_call>…</tool_call>`` instead of the
  structured tool-call field; the LLM client parses and executes that form
  rather than speaking it. Tool selection also receives recent conversation
  context so a follow-up such as “het onderwerp is …” can use the prior
  Wikipedia request.
* General free-form questions use a short Dutch prompt with the configured
  OpenAI-compatible provider. No side-effecting tools or game-state bypasses are
  allowed yet.
* The Pi conversation client starts a continuous session with a short press,
  uses local VAD/endpointing, and sends detected utterances to the assistant.
  Games are normal agent requests; the separate client game mode is retired.

### Cline assistant backend

The general assistant is now routed through the Cline SDK sidecar by default;
the legacy Python assistant path remains available with
`ASSISTANT_BACKEND=legacy` for rollback.

```text
agent -> http://cline-agent:8790 -> Node 22 / ClineCore
```

* `agent/cline` contains the TypeScript sidecar.
* `agent/cline/config` is the host-mounted `CLINE_DIR` containing
  `data/settings/cline_mcp_settings.json`, `skills/`, `rules/`, `hooks/` and
  persisted sessions.
* Skills use Cline's `SKILL.md` format. The SDK parses the YAML frontmatter
  strictly: quote descriptions containing `:` (for example
  `description: " ... Gebruik bij: ..."`), otherwise the skill is silently
  omitted from the model catalog. The VS Code UI may show a skill that the
  strict SDK loader rejects.
* `skills` exposes the native catalog. Skill editing uses Cline's native
  `read_files` and `editor` tools, the same file tool set used by
  the VS Code agent. The host skills directory is bind-mounted at
  `/workspace/skills` as well as `/config/skills`, so the agent edits
  `skills/<slug>/SKILL.md` with normal workspace-relative paths.
* There is no separate skill-editing MCP server. The only sidecar MCP server is
  `session-manager`, used for list/read/end of voice-session history.
  `run_commands`, `fetch_web_content` and `search_codebase` remain disabled;
  `skills`, `ask_question`, `read_files`, `editor`, `web_search` and
  `fetch_page` are enabled. Cline exposes one of `editor` or `apply_patch`
  depending on which variant is enabled; this sidecar selects `editor`.
* The sidecar includes the current Brussels date/time and active Python session
  ID in each new Cline system prompt. `POST /v1/session/close` calls
  `cline.stop`; the Python service calls it after an ended session's final reply,
  so a new microphone press starts with a fresh Cline context.
* Cline's native editor accepts absolute paths by design, while the sidecar has
  no interactive VS Code approval layer. The system prompt restricts the agent
  to relative paths inside `/workspace`. If hard enforcement is required later,
  it belongs in a generic workspace-path executor shared by all file tools, not
  in a one-off skills API.
* `web_search`/`fetch_page` call the Python internal tool bridge, preserving
  the existing SearXNG, SSRF and RSS/consent-gate behavior.
* The sidecar forwards only `text-delta`, `progress`, `question`, `final` and
  `error` events; reasoning and usage internals are not spoken.
* `ask_question` pauses a run. The API response has
  `status: "needs_input"` with `question` and `request_id`; the next assistant
  request in the same session resumes it.
* Direct time/date/help/repeat commands still bypass the agent.
* The STT/TTS/audio path is unchanged.

The internal bridge is protected by `MADAM_INTERNAL_TOKEN` and is not a public
tool endpoint.

### Skills workspace



* Declarative skills live under the mounted `/workspace/skills` volume:
  `drafts/<slug>/`, `active/<slug>/`, and `audit.jsonl`.
* The assistant can list skills, create a draft, and activate it on explicit
  request. Active skill instructions are added to the assistant system prompt.
  Skill-management tools are only exposed when the request explicitly mentions
  skills, a concept, activation or learning; a stray `list_skills` choice is
  ignored for ordinary questions.
* Active skill triggers are matched against normalized spoken forms, e.g.
  “Woord Brugge” is normalized to `woordbruggen`.
* A triggered active skill is routed through the model without an unnecessary
  web search.
* No Python is imported or executed. The store enforces a path jail, bounded
  fields, generated slugs and an audit log.
* A text/web review UI and executable/MCP skills are later work; voice
  activation is the current approval mechanism.


```bash
# Enrollment (consent is mandatory and explicit)
curl -sS -H "Authorization: Bearer $MADAM_DEVICE_TOKEN" \
  -F file=@vic.wav -F player_id=p1 -F name=Vic -F consent=true \
  http://127.0.0.1:8787/v1/speakers/enroll

# Identification
curl -sS -H "Authorization: Bearer $MADAM_DEVICE_TOKEN" \
  -F file=@who.wav http://127.0.0.1:8787/v1/speakers/identify

# Delete
curl -sS -X DELETE -H "Authorization: Bearer $MADAM_DEVICE_TOKEN" \
  http://127.0.0.1:8787/v1/speakers/p1
```

The model is WeSpeaker VoxCeleb ResNet34 (256-D, ~26 MB), mounted read-only at
`/models/wespeaker_en_voxceleb_resnet34.onnx`; download it into
`agent/models/` for local runs:

```bash
mkdir -p agent/models
curl -L --fail -o agent/models/wespeaker_en_voxceleb_resnet34.onnx \
  https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_resnet34.onnx
```

Threshold defaults to **0.80** (conservative; two different synthetic Chirp
voices scored 0.699).  Calibrate on real voices before enabling automatic
player switching.  Voice embeddings are biometric data: enrollment requires
explicit consent, identification uses only consented profiles, and the delete
endpoint removes them.  Raw audio is never written to disk.

## LLM policy

* OpenAI-compatible client; production currently points at OpenRouter
  (`LLM_BASE_URL=https://openrouter.ai/api/v1`) with
  `deepseek/deepseek-v4.1-flash-1017`. Groq remains a supported fallback
  (`https://api.groq.com/openai/v1`, `openai/gpt-oss-20b`).
* The key is read from `LLM_API_KEY`, then `LLM_API_KEY_FILE`, then
  `GROQ_API_KEY`. Compose mounts the OpenRouter key read-only at
  `/run/secrets/openrouter.key`.
* Reasoning models consume tokens before the spoken answer; set
  `LLM_MAX_TOKENS` high enough (currently 1200) or the response may be empty
  with `finish_reason=length`.
* Explicit commands and single words bypass the LLM; free-form text uses tools.
* Fallbacks: Gemini 3.8 Flash, OpenAI `gpt-5-mini` (config change, not rewrite).
* `reasoning_effort=low`; narration uses a larger token budget because reasoning
  models return empty content when the budget is too small.
* LLM narration is safety-checked against the deterministic result; on a miss or
  provider failure the engine narration is used.
* Keep context small: last 6–10 turns + rules summary + player profile;
  target <2K tokens/turn.  Groq free tier is ~200K tokens/day; paid is cents
  per thousand turns.
* The LLM narrates/hints and chooses among **legal** actions through validated
  tools.  It never writes scores or changes game state directly.

## Game engine

The engine is deterministic and independent of the LLM.  M1 implements the
last-letter word game in `agent/app/game/word_game.py`:

* subject agreed at game creation (`dieren`, `fruit`, `landen`, `beroepen`);
* next word starts with the last letter of the previous word;
* no repeats; one point per letter;
* `pas`, `stop`, `max_turns`, winner/tie handling;
* bundled normalized word lists per subject; unknown subjects fall back to
  mechanical validation.

Rules are versioned in `agent/rules/word_game.json`; word lists in
`agent/app/data/word_banks.json`.  The API stores full game state as JSON and
mirrors scores, so new game types do not need schema migrations.

## Memory and privacy

SQLite tables include `players`, `voice_profiles`, `games`, `turns`, `scores`,
`facts`, `summaries`, `rules_versions`, `tts_cache`.  M3 uses games, turns,
scores, players and `tts_cache`; M4 uses `voice_profiles` (embedding,
model, threshold, consent).  Raw enrollment audio is never stored.

Voice embeddings are biometric data: enrollment requires **explicit consent**,
identification only compares consented profiles, and
`DELETE /v1/speakers/{player_id}` removes a player's profile(s).  The embedding
is a 256-D float32 BLOB from WeSpeaker VoxCeleb ResNet34; the model is mounted
read-only and is not committed.  The default threshold is **0.80**; it needs
calibration on real voices before automatic player switching is trusted.

## Deployment

Now (LAN):

```bash
cd agent
docker compose up -d --build
curl http://192.168.68.131:8787/v1/health
```

* Docker `restart: unless-stopped`; SQLite bind mount `agent/data/`.
* Port bound to **192.168.68.131:8787**, not all interfaces.
* Rotate `MADAM_DEVICE_TOKEN` in `agent/.env` (mode 600); the Pi keeps it in
  `/home/vic/km/madam.env` (mode 600), loaded by `madam_client.py`.
* Run `tools/harden_host.sh` with sudo to enable UFW (allow SSH and 8787 only
  from `192.168.68.0/24`) and mask sleep targets.  UFW was installed but
  disabled on 2026-12-03; the LAN-only port binding is the current restriction.
* Static DHCP reservations are required for both ends:
  * Pi `wlan0` `b8:27:eb:b0:67:12` → `192.168.68.158`
  * agent host `wlp4s0` `10:63:c8:d9:1a:b7` → `192.168.68.131`
* Backups: `tools/backup_agent.py` uses SQLite's online backup API, verifies
  `PRAGMA integrity_check`, and prunes files older than 30 days.  A user cron
  runs it daily at 04:30 into `agent/data/backups/`.
* Do not expose 8787 to the internet; VPS deployment adds Caddy TLS.

Later (VPS): same image/Compose; Caddy TLS; copy `data/` + `.env`; change
`MADAM_BASE` on the Pi.  No code changes.

## Costs

| Item | LAN now | VPS later |
|---|---|---|
| Hosting | €0 (vicstp) | ~€6–8/month |
| LLM (Groq) | free tier / ~€0.1–0.5 per 1,000 turns paid | same |
| STT (Google Cloud) | 60 free min/month, then ~$0.024/min | same |
| TTS (Google Chirp3) | 1M chars/month free | same |
| Speaker ID | €0 local | €0 |

At hobby scale the cloud bill is cents; hosting dominates.

## Milestones

* **M0/M1** — scaffold, SQLite, deterministic word game, text API: **done**.
* **M2** — Groq 20B/120B LLM interpretation with validated tools and safe
  narration: **done** (2026-12-02).  `/v1/agent` falls back to the deterministic
  parser and engine narration on provider/narration failure.
* **M3** — Google Cloud STT (production), Groq Whisper fallback, Google
  Chirp3 TTS, `/v1/turn`, TTS cache: **done** (2026-12-03; Google selected
  2026-12-07 after human short-word tests).
* **M4** — speaker enrollment/identification (sherpa-onnx/WeSpeaker), consent
  and deletion: **done** (2026-12-03). Live model: 256-D embeddings, threshold
  0.80; same synthetic voice 1.00, different 0.699. Live HTTP enroll/identify/
  delete confirmed.
* **M5** — Pi conversation client for the ReSpeaker V2: **deployed** and
  compile/text-tested (`tools/madam_client.py`). Short press creates a new
  server session; local WebRTC/energy VAD/endpointing, Cline steering while a
  request runs, half-duplex TTS, agent-driven session end with a structured
  server signal, local goodbye only as fallback, arcade button GPIO27, LED
  GPIO22 (never GPIO26 / HAT `AUD_RST`), text/file test modes. The separate
  game client mode is retired; games are agent requests. A live button/speaker
  session test is still needed.
* **M6** — LAN production: token rotated, port bound to `192.168.68.131`,
  Pi env file mode 600, daily SQLite backup cron, host-hardening script:
  **mostly done** (2026-12-03).  Host UFW/sleep changes still need sudo; static
  DHCP reservations still need the router.
* **Assistant mode** — persistent server-owned sessions,
  `/v1/assistant`, `/v1/assistant/turn`, session list/read/end API, Cline
  session MCP server, deterministic time/date/help/repeat and short Groq
  chats; Pi tap-to-start conversation session with agent-driven end:
  **done** (2026-12-21). Side-effecting tools, streaming, full-duplex and
  semantic turn detection are later milestones.
* **M7** — VPS migration (TLS, data copy, DNS).
