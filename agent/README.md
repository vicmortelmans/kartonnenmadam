# Kartonnen Madam agent — M0–M2

Agent service with a deterministic **last-letter word game** and a Groq
natural-language front end.  The Raspberry Pi/audio client comes later; the
text loop is testable with `curl` today.

## What is here

* FastAPI service on port **8787**
* SQLite game/turn/score storage (`data/madam.db`)
* Deterministic word-game engine, Dutch narration, Groq LLM interpretation (M2)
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

## Next milestones

* M2: Groq `openai/gpt-oss-20b` (quality switch `gpt-oss-120b`) via the
  OpenAI-compatible client; LLM narration/referee with validated tools.
* M3: Groq Whisper STT + Google Chirp3 `nl-BE` TTS + `/v1/turn`.
* M4: local speaker embeddings/enrollment (sherpa-onnx/WeSpeaker).
* M5: Pi client for the ReSpeaker V2.
