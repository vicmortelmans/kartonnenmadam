# Kartonnen Madam agent — M0/M1

Text-only agent service with a deterministic **last-letter word game**.  The
Raspberry Pi/audio client comes later; M1 is deliberately testable with `curl`.

## What is here

* FastAPI service on port **8787**
* SQLite game/turn/score storage (`data/madam.db`)
* Deterministic word-game engine, Dutch narration, no LLM required yet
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
docker compose up -d --build
curl http://127.0.0.1:8787/v1/health
```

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

## Next milestones

* M2: Groq `openai/gpt-oss-20b` (quality switch `gpt-oss-120b`) via the
  OpenAI-compatible client; LLM narration/referee with validated tools.
* M3: Groq Whisper STT + Google Chirp3 `nl-BE` TTS + `/v1/turn`.
* M4: local speaker embeddings/enrollment (sherpa-onnx/WeSpeaker).
* M5: Pi client for the ReSpeaker V2.
