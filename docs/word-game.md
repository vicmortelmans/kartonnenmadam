# Word game: last letter, same subject

## Rules

1. Players agree on a **subject** before the game, for example `dieren`.
2. The first player names a word in that subject.
3. Each next word must start with the **last letter** of the previous word.
4. A word may be used only once.
5. A valid word scores **one point per letter**.
6. A player who cannot answer says **`pas`**.
7. The game ends after `max_turns` or when someone says **`stop`**.
8. Highest score wins; equal top scores are a tie.

Bundled subjects: `dieren`, `fruit`, `landen`, `beroepen`.  A new subject is a
key in `agent/app/data/word_banks.json` with normalized lowercase words.

## Normalization

* Case-insensitive; accents are stripped (`Café` → `cafe`).
* Only letters are accepted; digits/spaces/punctuation are rejected.
* The required letter is the last character of the normalized word.  A word
  ending in `ij` therefore requires `j` (for example `ijsbeer` → `r`).
* If the bundled list has **no unused candidate** for the required letter, the
  next player may choose a fresh word; the narration says so and the API sets
  `free_choice: true`.
* If the subject has no bundled list, only the mechanical rules are checked
  (`has_word_bank: false`); an LLM referee can later judge subject membership.

## Example (subject `dieren`)

| Turn | Player | Word | Why | Score |
|---|---|---|---|---|
| 1 | Vic | `aap` | first word | 3 |
| 2 | Emma | `poes` | starts with `p` | 4 |
| 3 | Vic | `slang` | starts with `s` | 5 |
| 4 | Emma | `giraf` | starts with `g` | 5 |
| 5 | Vic | `fazant` | starts with `f` | 6 |
| 6 | Emma | `tijger` | starts with `t` | 6 |
| 7 | Vic | `rat` | starts with `r` | 3 |

Rejected examples: `beer` when `p` is required; `rat` a second time; `computer`
when the `dieren` list is strict.

## API

```bash
# create
curl -s -X POST http://192.168.68.131:8787/v1/games \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"game_type":"word_game","subject":"dieren","players":["Vic","Emma"],"max_turns":100}'

# submit a word
curl -s -X POST http://192.168.68.131:8787/v1/games/<id>/actions \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"player_id":"p1","action":{"type":"submit_word","word":"aap"}}'

# text-only loop
curl -s -X POST http://192.168.68.131:8787/v1/agent \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"text":"poes","game_id":"<id>","player_id":"p2"}'
```

Text commands: a single word submits; `pas`, `status`, `stop`/`einde`, `help`.
The API returns a Dutch `narration` suitable for TTS later.

## Determinism and LLM boundary

The engine owns legality, turn order, scores and winners.  M2 adds a Groq LLM
that interprets free-form text through validated tools (`submit_word`,
`pass_turn`, `get_status`, `end_game`).  The engine still applies and validates
every action; LLM narration is accepted only if a safety check finds the
expected word/next player/letter (or pass/end facts), otherwise deterministic
Dutch narration is used.  A semantic subject check can be added later, but the
LLM must never edit scores directly.

