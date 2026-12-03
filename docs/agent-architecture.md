# Agent architecture (M0–M3)

Status 2026-12-03: **M0, M1, M2 and M3 implemented** in `agent/` and running
on the LAN host `vicstp` at `http://192.168.68.131:8787`.  Groq interprets
free-form text via validated tools; the deterministic engine owns legality and
scores.  M3 adds Groq Whisper STT, Google Chirp3-HD Dutch TTS, a disk-backed
TTS cache, and `POST /v1/turn` (WAV in → WAV out).

## Hosts

| Role | Now | Later |
|---|---|---|
| Audio terminal | Raspberry Pi 3 B + ReSpeaker V2 | same |
| Agent | `vicstp` 192.168.68.131:8787, Docker | small VPS (Hetzner CX22 class) |
| LLM | Groq `openai/gpt-oss-20b` (default), `gpt-oss-120b` (quality) | same, provider-agnostic |
| STT | Groq `whisper-large-v3-turbo` | same / Google fallback |
| TTS | Google Chirp3-HD `nl-BE` (`...-Achernar`) | Piper fallback |
| Speaker ID | local sherpa-onnx/WeSpeaker on the agent (M4) | same |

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
   ├─ provider clients: Groq LLM/STT, Google TTS, fallbacks
   ├─ WAV validation, TTS cache (/data/tts)
   ├─ speaker embeddings (M4)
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
* STT: Groq Whisper (`whisper-large-v3-turbo`), language defaults to `nl`.
* Agent: deterministic game semantics; the existing LLM path is used for
  free-form text.
* TTS: Google Chirp3-HD `nl-BE`, `LINEAR16` 24 kHz, cached by text+voice hash
  under `MADAM_TTS_CACHE_DIR` (`/data/tts`).
* Errors: `400` bad/empty WAV, `401` auth, `404` unknown game, `413` too large,
  `422` no speech, `502` provider failure, `503` STT/TTS not configured.

## LLM policy

* OpenAI-compatible client, `LLM_BASE_URL=https://api.groq.com/openai/v1`.
* Default `openai/gpt-oss-20b`; quality switch `openai/gpt-oss-120b`.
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
scores, players and `tts_cache`; voice profiles remain for M4.

Voice profiles will store **embeddings, not raw audio**, with a consent flag,
threshold and deletion path.  Voice embeddings are biometric data: explicit
consent, purpose limitation, encryption at rest, minimal retention; extra care
if children play.

## Deployment

Now (LAN):

```bash
cd agent
docker compose up -d --build
curl http://192.168.68.131:8787/v1/health
```

* Docker `restart: unless-stopped`; SQLite bind mount `agent/data/`.
* Bind/firewall the port to the LAN; do not expose it to the internet.
* Give `vicstp` a static DHCP lease and disable suspend/sleep.
* Nightly backup: `sqlite3 data/madam.db ".backup 'backups/madam-$(date +%F).db'"`.

Later (VPS): same image/Compose; Caddy TLS; copy `data/` + `.env`; change
`MADAM_BASE` on the Pi.  No code changes.

## Costs

| Item | LAN now | VPS later |
|---|---|---|
| Hosting | €0 (vicstp) | ~€6–8/month |
| LLM (Groq) | free tier / ~€0.1–0.5 per 1,000 turns paid | same |
| STT (Groq Whisper) | free 8 h audio/day; $0.04/audio hour paid | same |
| TTS (Google Chirp3) | 1M chars/month free | same |
| Speaker ID | €0 local | €0 |

At hobby scale the cloud bill is cents; hosting dominates.

## Milestones

* **M0/M1** — scaffold, SQLite, deterministic word game, text API: **done**.
* **M2** — Groq 20B/120B LLM interpretation with validated tools and safe
  narration: **done** (2026-12-02).  `/v1/agent` falls back to the deterministic
  parser and engine narration on provider/narration failure.
* **M3** — Groq Whisper STT, Google Chirp3 TTS, `/v1/turn`, TTS cache:
  **done** (2026-12-03). Live local verification transcribed Google TTS audio
  through Groq and returned a Google WAV.
* **M4** — speaker enrollment/identification (sherpa-onnx/WeSpeaker), consent
  and deletion.
* **M5** — Pi client for the ReSpeaker V2 (button/LED, PTT, local command
  grammar).
* **M6** — LAN production (firewall, static lease, backups, monitoring).
* **M7** — VPS migration (TLS, data copy, DNS).
