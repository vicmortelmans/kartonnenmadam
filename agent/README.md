# Kartonnen Madam agent — M0–M3

Agent service with a deterministic **last-letter word game**, a Groq
natural-language front end, and a voice turn endpoint (Groq Whisper STT +
Google Chirp3-HD TTS).  The Raspberry Pi/audio client comes next; the text and
audio loops are testable with `curl` today.

## What is here

* FastAPI service on port **8787**
* SQLite game/turn/score storage (`data/madam.db`) and TTS WAV cache
* Deterministic word-game engine, Dutch narration, Groq LLM interpretation (M2)
* `POST /v1/turn`: WAV in → transcript → game reply → WAV out (M3)
* Groq `whisper-large-v3-turbo` STT and Google Chirp3-HD `nl-BE` TTS
* Bearer-token auth (`MADAM_DEVICE_TOKEN`; disabled if empty)
* Dockerfile + Compose for `vicstp` / later VPS

## Run locally (without Docker)

```bash
cd agent
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-dev.txt
pytest
MADAM_DB_PATH=/tmp/madam.db MADAM_DEVICE_TOKEN=dev-token \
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
TOKEN=dev-token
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

## M2: Groq LLM

The natural-language `/v1/agent` endpoint uses Groq when `GROQ_API_KEY` is set:

* default `openai/gpt-oss-20b`; set `MADAM_LLM_QUALITY=1` for
  `openai/gpt-oss-120b`;
* tool calls: `submit_word`, `pass_turn`, `get_status`, `end_game`;
* explicit commands (`pas`, `status`, `stop`, `help`) and single words bypass
  the LLM for latency/correctness; genuinely free-form text goes to Groq;
* `reasoning_effort=low` and a larger narration budget (reasoning models return
  empty content if the token budget is too small);
* the deterministic engine still validates legality and owns scores;
* LLM narration is used only when a safety check confirms the word, next player
  and required letter (or the pass/end facts); otherwise the engine narration
  is used.  `MADAM_LLM_NARRATE=0` disables the second call entirely.

If the provider fails, `/v1/agent` falls back to the deterministic text parser.
`/v1/games/{id}/actions` never calls the LLM.

## M3: voice turns

`POST /v1/turn` accepts a multipart WAV (`file`) and optional `game_id`,
`player_id`, `language`; it returns `audio/wav` with:

* `X-Madam-Transcript` — percent-encoded Whisper transcript
* `X-Madam-Reply` — percent-encoded Dutch reply
* `X-Madam-Game-Id`
* `X-Madam-TTS-Cache: hit|miss`

Input must be 16-bit PCM WAV, mono/stereo, 8–48 kHz, 0.2–30 s.  STT uses Groq
`whisper-large-v3-turbo`; TTS uses Google Chirp3-HD `nl-BE`
(`nl-BE-Chirp3-HD-Achernar`, 24 kHz `LINEAR16`).  WAVs are cached by
text+voice hash under `MADAM_TTS_CACHE_DIR` and recorded in the `tts_cache`
table.

Environment (see `.env.example`): `GROQ_API_KEY`, `STT_MODEL`,
`STT_LANGUAGE`, `GOOGLE_APPLICATION_CREDENTIALS`, `TTS_VOICE`, `TTS_LANGUAGE`,
`TTS_SAMPLE_RATE`, `MADAM_TTS_CACHE_DIR`.  The Google service-account JSON is
mounted at `/secrets/cloud_speech.json` and is never committed.

## Next milestones

* M4: local speaker embeddings/enrollment (sherpa-onnx/WeSpeaker).
* M5: Pi client for the ReSpeaker V2.
* M6: LAN production (firewall, lease, backups).
* M7: VPS migration.
