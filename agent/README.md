# Kartonnen Madam agent — M0–M6

Agent service with a legacy deterministic **last-letter word game**, a Groq
natural-language front end, a voice turn endpoint (Google Cloud STT `nl-BE`
by default, with a Groq Whisper fallback; Google Chirp3-HD TTS), and local
speaker enrollment/identification. The Pi conversation client now sends games
through the general agent; the deterministic game endpoints remain available
for compatibility.

## What is here

* FastAPI service on port **8787**
* SQLite game/turn/score storage (`data/madam.db`) and TTS WAV cache
* Deterministic word-game engine, Dutch narration, Groq LLM interpretation (M2)
* `POST /v1/turn`: WAV in → transcript → game reply → WAV out (M3)
* Google Cloud STT `nl-BE` (production) with Groq Whisper fallback; Google
  Chirp3-HD `nl-BE` TTS
* Local WeSpeaker speaker profiles with consent + deletion (M4)
* Bearer-token auth (`MADAM_DEVICE_TOKEN`; disabled if empty)
* Dockerfile + Compose for `vicstp` / later VPS

## Run locally (without Docker)

```bash
cd agent
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
pytest
MADAM_DB_PATH=/tmp/madam.db MADAM_DEVICE_TOKEN=change-me \
  uvicorn app.main:app --host 127.0.0.1 --port 8787
```

## Run with Docker

```bash
cd agent
cp .env.example .env        # edit the token; never commit it
mkdir -p secrets
cp ~/cloud_speech.json secrets/cloud_speech.json && chmod 600 secrets/cloud_speech.json
docker compose up -d --build
curl http://127.0.0.1:8787/v1/health
```

Compose mounts `./secrets` read-only at `/secrets`; `.env` sets
`GOOGLE_APPLICATION_CREDENTIALS=/secrets/cloud_speech.json`.  The Google key is
never baked into the image.

On the LAN, the Pi calls `http://192.168.68.131:8787`; keep the port firewalled
to `192.168.68.0/24`.

## API examples

```bash
TOKEN=$(grep '^MADAM_DEVICE_TOKEN=' .env | cut -d= -f2-)
curl -s http://127.0.0.1:8787/v1/health

curl -s -X POST http://127.0.0.1:8787/v1/games \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"game_type":"word_game","subject":"dieren","players":["Vic","Emma"]}'

curl -s -X POST http://127.0.0.1:8787/v1/games/<id>/actions \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"player_id":"p1","action":{"type":"submit_word","word":"aap"}}'

curl -s -X POST http://127.0.0.1:8787/v1/agent \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"text":"poes","game_id":"<id>","player_id":"p2"}'

# WAV in / WAV out (headers are percent-encoded)
curl -sS -D /tmp/madam.headers \
  -H "Authorization: Bearer $TOKEN" \
  -F file=@turn.wav -F game_id="<id>" -F player_id=p1 \
  -o /tmp/madam-reply.wav \
  http://127.0.0.1:8787/v1/turn
```

Text commands: a single word submits; `pas`, `status`, `stop`/`einde`, `help`.

## General assistant mode

`POST /v1/assistant` and `POST /v1/assistant/turn` add a separate conversational
assistant without changing the game:

```bash
curl -s -X POST http://127.0.0.1:8787/v1/assistant \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"text":"Hoe laat is het?"}'

# Voice in / voice out; session id is returned in X-Madam-Session-Id.
curl -sS -D /tmp/as.headers \
  -H "Authorization: Bearer $TOKEN" \
  -F file=@turn.wav \
  -o /tmp/as-reply.wav \
  http://127.0.0.1:8787/v1/assistant/turn
```

The general assistant uses the Cline SDK sidecar (`madam-cline`) for free-form
turns; the Python service keeps STT/TTS, direct time/date/help/repeat and the
deterministic game. Cline skills live in `agent/cline/config/skills/` and the
same directory is mounted at `/workspace/skills`, so Cline's native
`read_files` and `editor` tools edit them just like other
workspace files. Cline session state is persisted under
`agent/cline/config/data/`.

Each microphone session is server-owned and archived. The Python API exposes
`POST /v1/assistant/sessions`, `GET /v1/assistant/sessions`,
`GET /v1/assistant/sessions/{id}` and
`POST /v1/assistant/sessions/{id}/end`. The Cline `session-manager` MCP server
(`session_list`, `session_read`, `session_end`) uses the token-protected
`/internal/sessions` variant. `session_end` marks the DB record; after the
final reply the Python service calls the sidecar's `/v1/session/close`, which
stops the Cline runtime without deleting the transcript.

The first version supports persistent sessions, deterministic time/date/help/
repeat tools, Cline web tools through the local SearXNG bridge, and native Cline
skills. The Pi client uses the assistant conversation session:

```bash
/home/vic/km/madam_client.py --text "Hoe laat is het?"
/home/vic/km/madam_client.py                    # short press starts session
```

The client captures continuously during a session and sends complete
utterances to the assistant. While a Cline request is running, the next
utterance is sent to `/v1/assistant/steer/turn`, which forwards the recognized
text to the active Cline session via `/v1/steer`. The original request continues
and its final answer is played normally. A short press while the agent is not
speaking does nothing. Each short press creates a new server session; the agent
ends it when the user asks to stop, and the server returns a structured
session-ended signal. The local goodbye list remains only as a fallback.

## Word game rules

* Players agree on a subject (bundled: `dieren`, `fruit`, `landen`, `beroepen`).
* First word: any word in the subject.
* Each next word starts with the last letter of the previous word.
* No repeats; one point per letter.
* `pas` skips your turn; `stop` ends the game; highest score wins.
* If the bundled word list has no unused candidate for a letter, the next player
  may choose a fresh word (the narration says so).

The rules are versioned in `rules/word_game.json`; the word lists are in
`app/data/word_banks.json`.  Add a subject by adding a key with normalized
lowercase words.

## M2: OpenAI-compatible LLM

The natural-language `/v1/agent` endpoint uses an OpenAI-compatible LLM when
`LLM_API_KEY`, `LLM_API_KEY_FILE` or `GROQ_API_KEY` is set. The current
production configuration uses OpenRouter with
`deepseek/deepseek-v4.1-flash-1017`; Groq `openai/gpt-oss-20b` remains the
low-latency fallback.

* default model comes from `LLM_MODEL`; `MADAM_LLM_QUALITY=1` selects
  `LLM_MODEL_QUALITY`;
* tool calls: `submit_word`, `pass_turn`, `get_status`, `end_game`;
* explicit commands (`pas`, `status`, `stop`, `help`) and single words bypass
  the LLM for latency/correctness; genuinely free-form text goes to the
  configured provider;
* `reasoning_effort=low` and a larger token budget for reasoning models; they
  return empty content if the budget is too small;
* the deterministic engine still validates legality and owns scores;
* LLM narration is used only when a safety check confirms the word, next player
  and required letter (or the pass/end facts); otherwise the engine narration
  is used.  `MADAM_LLM_NARRATE=0` disables the second call entirely.

If the provider fails, `/v1/agent` falls back to the deterministic text parser.
`/v1/games/{id}/actions` never calls the LLM.

## M3: voice turns

`POST /v1/turn` accepts a multipart WAV (`file`) and optional `game_id`,
`player_id`, `language`; it returns `audio/wav` with:

* `X-Madam-Transcript` — percent-encoded speech transcript
* `X-Madam-Reply` — percent-encoded Dutch reply
* `X-Madam-Game-Id`
* `X-Madam-TTS-Cache: hit|miss`

Input must be 16-bit PCM WAV, mono/stereo, 8–48 kHz, 0.2–30 s.  Production
STT is Google Cloud STT `nl-BE` (short words are padded to 1.6 s); set
`STT_PROVIDER=groq` for Whisper `whisper-large-v3`.  Google production STT
uses `GOOGLE_STT_MODEL=command_and_search` (the previous default model was less
confident on short commands).  TTS uses Google
Chirp3-HD `nl-BE` (`nl-BE-Chirp3-HD-Achernar`, 24 kHz `LINEAR16`).  WAVs are
cached by text+voice hash under `MADAM_TTS_CACHE_DIR` and recorded in the
`tts_cache` table. TTS output is peak-normalized; near-silent cache entries are
resynthesized, because Chirp3 occasionally returns a very quiet take for short
replies such as “Ja.”.

Environment (see `.env.example`): `LLM_BASE_URL`, `LLM_MODEL`,
`LLM_API_KEY`/`LLM_API_KEY_FILE`/`GROQ_API_KEY`, `STT_PROVIDER`,
`STT_MODEL`, `GOOGLE_STT_MODEL`, `STT_LANGUAGE`, `STT_PROMPT`,
`GOOGLE_APPLICATION_CREDENTIALS`,
`TTS_VOICE`, `TTS_LANGUAGE`, `TTS_SAMPLE_RATE`, `MADAM_TTS_CACHE_DIR`.  The
OpenRouter key is mounted read-only at `/run/secrets/openrouter.key`; the
Google service-account JSON is mounted at `/secrets/cloud_speech.json`.  Neither
is committed.

## M4: speaker enrollment/identification

Download the optional WeSpeaker model (≈26 MB) into `models/`; Compose mounts
it read-only at `/models`:

```bash
mkdir -p models
curl -L --fail -o models/wespeaker_en_voxceleb_resnet34.onnx \
  https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_resnet34.onnx
```

Endpoints (all require auth):

```bash
# explicit consent is mandatory; stores only a 256-D embedding
curl -sS -H "Authorization: Bearer $TOKEN" \
  -F file=@vic.wav -F player_id=p1 -F name=Vic -F consent=true \
  http://127.0.0.1:8787/v1/speakers/enroll

curl -sS -H "Authorization: Bearer $TOKEN" \
  -F file=@who.wav http://127.0.0.1:8787/v1/speakers/identify

curl -sS -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8787/v1/speakers

curl -sS -X DELETE -H "Authorization: Bearer $TOKEN" \
  http://127.0.0.1:8787/v1/speakers/p1
```

* Model: **WeSpeaker VoxCeleb ResNet34**, 256-D, CPU via sherpa-onnx.
* Threshold: **0.80** default (different synthetic Chirp voices scored 0.699;
  same voice 1.00).  Calibrate on real voices before trusting automatic
  player switching.
* Consent: enrollment without `consent=true` is rejected (403); identification
  only considers consented profiles.
* Privacy: raw WAVs are processed in memory and never stored; only the embedding
  BLOB, model, threshold and timestamp are persisted.
* Deletion: `DELETE /v1/speakers/{player_id}` removes all profiles for that
  player.  The game player record remains.
* Without the model the speaker endpoints return 503; text/voice turns continue
  to work.

## M5: Pi conversation client

`tools/madam_client.py` is deployed on the Pi at
`/home/vic/km/madam_client.py`. A short press creates a new server-owned
conversation session; a local WebRTC/energy VAD/endpointer sends complete
utterances to the assistant. The LED on **GPIO22** stays on while listening,
and playback pauses microphone capture. Ask naturally to stop; the agent calls
`session-manager__session_end`, the server archives the transcript and the
final turn returns `X-Madam-Session-Ended: true`. The local goodbye phrase list
is only a fallback. A short press while the agent is not speaking is ignored; a
press during playback interrupts the reply. Use `--file`, `--record-seconds`,
or `--text` for setup/testing.
Do not use GPIO26 (HAT AUD_RST) or GPIO17 (HAT button) for the LED.

## Next milestones

* M6: LAN hardening (rotated token, LAN-only bind, backups done; UFW/sleep
  need host sudo, static leases need the router).
* M7: VPS migration.
