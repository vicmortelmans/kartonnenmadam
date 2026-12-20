# STT evaluation lab

This is the host-side test bench for the STT accuracy problem. It is deliberately
separate from the production `/v1/turn` path: it sends WAV files directly to an
STT provider so game logic and TTS do not influence the measurement.

## Current status (2026-12-07)

* Fixed corpus: `tools/stt_corpus.json` (commands, game words, context phrases,
  silence/noise negatives).
* Google TTS fixture generation works with the existing service account.
* ffmpeg acoustic simulation works: clean 48 kHz stereo, 16 kHz mono,
  muffled/low-pass, quiet, pink-noise, clipped, and far/reverberant variants.
* Groq turbo/`whisper-large-v3` and Google Cloud STT are compared with and
  without phrase hints; Google is now the production provider (see below).
* Generated files live in `stt-lab/` and are git-ignored.

The lab can run while the Pi is off. The physical microphone/speaker tests are
the next stage and still need the Pi.

## Commands

Use the agent virtualenv, because it has the Google TTS client and `httpx`:

```bash
cd /home/vic/kartonnenmadam

# 1. Generate/cache TTS fixtures (costs a few TTS characters).
agent/.venv/bin/python tools/stt_lab.py fixtures

# 2. Create repeatable acoustic variants with ffmpeg.
agent/.venv/bin/python tools/stt_lab.py simulate

# 3. Compare models/prompts; cached calls are reused automatically.
agent/.venv/bin/python tools/stt_lab.py transcribe \
  --models whisper-large-v3-turbo,whisper-large-v3 \
  --variants clean48,mono16,muffle,quiet,noisy,clip,far \
  --output stt-lab/results/prompt.jsonl

# 4. Without the prompt, for an A/B baseline.
agent/.venv/bin/python tools/stt_lab.py transcribe \
  --no-prompt --prompt-name none \
  --models whisper-large-v3-turbo,whisper-large-v3 \
  --variants clean48,mono16,muffle,quiet,noisy,clip,far \
  --output stt-lab/results/no-prompt.jsonl

# 5. Score one file, or combine several runs before scoring.
agent/.venv/bin/python tools/stt_lab.py score \
  --input stt-lab/results/prompt.jsonl

cat stt-lab/results/prompt.jsonl stt-lab/results/google-prompt-v2.jsonl \
  > stt-lab/results/combined.jsonl
agent/.venv/bin/python tools/stt_lab.py score \
  --input stt-lab/results/combined.jsonl
```

Google's synchronous v1 recognizer silently returns an empty result for very
short words. The lab pads all Google inputs with one second of trailing silence
(`apad=pad_dur=1.0`) before recognition; this is a property of that API, not of
the fixture corpus.

`score` writes `stt-lab/results/summary.json`, `summary.md`, and prints a
per-provider/model/prompt/variant table with exact command and word rates,
WER/CER, no-speech false positives, clipping count, and p95 latency.

## Corpus

The default corpus is intentionally small and fixed. It covers:

* commands (`status`, `pas`, `stop`, `help`, `wat is de stand`),
* short and long Dutch words (`aap`, `oor`, `uil`, `raaf`, `poes`, `hond`,
  `noot`, `zebra`, `olifant`); a few are pronunciation diagnostics and are not
  guaranteed to be legal in the bundled game bank,
* context phrases (`Ik zeg aap`, `Het woord is aap`, `Doe maar status`,
  `Ik wil passen`),
* negatives (silence and pink noise).

Add entries to `tools/stt_corpus.json`; do not edit generated WAVs.

## Acoustic profiles

| Profile | Purpose |
|---|---|
| `clean48` | upper bound: 48 kHz stereo, no degradation |
| `mono16` | front-end comparison: 16 kHz mono |
| `muffle` | high-pass + 3 kHz low-pass + −6 dB, like cloth/cardboard |
| `quiet` | −12 dB, like a farther or softer speaker |
| `noisy` | pink noise mixed under the speech |
| `clip` | deliberate clipping, to show why capture gain matters |
| `far` | low-pass, attenuation and short echo |

These are approximations, not a substitute for the Pi speaker/HAT physical
tests. The physical matrix will add distance, angle, actual cloth/cardboard
muffling, room noise, and human voices.

## Scoring rules

* Text is lowercased, accents removed, punctuation collapsed, and whitespace
  normalized.
* Commands and words use exact normalized match.
* Sentences use word error rate and character error rate.
* Negative fixtures count non-empty hypotheses as no-speech false positives.
* Duplicate runs for the same fixture/variant/provider/model/prompt are
  de-duplicated, keeping the latest row.
* Clipped variants are labelled so a model comparison on clipped audio is not
  mistaken for a model-quality result.

## Physical human matrix

The physical capture helper runs **on the Pi** and uses the arcade button as a
trigger (no TTS prompt, to avoid contaminating pronunciation):

```bash
# Copy the helper and corpus once.
scp tools/acoustic_capture.py tools/stt_corpus.json vic@google:/home/vic/km/

# On the Pi: one beep/LED blink per item; press/hold, speak, release.
python3 /home/vic/km/acoustic_capture.py \
  --corpus /home/vic/km/stt_corpus.json \
  --condition baseline --out /tmp/human-stt/baseline \
  --button-pin 27 --led-pin 22
```

Copy `baseline/` back to the workstation under `stt-human/`, then score:

```bash
agent/.venv/bin/python tools/human_stt_eval.py \
  --dir stt-human/baseline --provider google
```

The scorer applies the production peak normalization and reports exact,
WER/CER, command/word accuracy, peaks, and failures in `results.json`.
Condition labels are physical, not automatic: use `distance60`, `muffle`,
`noise`, etc., and keep the setup honest.

## First host results (synthetic, 2026-12-07)

Corpus: 20 fixtures × 7 variants × one `nl-BE` Chirp3 voice; 18 scored
speech items plus two negatives. This is a pipeline/model upper-bound test, not
a human-voice or HAT measurement.

Clean 48 kHz stereo (`clean48`):

| Provider | Model | Prompt | Exact | WER | Command | Word | No-speech FP | p95 |
|---|---|---|---|---:|---:|---:|---:|---:|---:|
| Google | Cloud STT v1 `nl-BE` | yes | 88.9% (16/18) | 0.111 | 80% (4/5) | 88.9% (8/9) | 0/2 | 1.20 s |
| Google | Cloud STT v1 `nl-BE` | no | 77.8% (14/18) | 0.222 | 80% (4/5) | 66.7% (6/9) | 0/2 | 1.00 s |
| Groq | `whisper-large-v3-turbo` | yes | 77.8% (14/18) | 0.222 | 80% (4/5) | 66.7% (6/9) | 2/2 | 1.27 s |
| Groq | `whisper-large-v3-turbo` | no | 66.7% (12/18) | 0.333 | 80% (4/5) | 44.4% (4/9) | 0/2 | 0.47 s |
| Groq | `whisper-large-v3` | yes | 72.2% (13/18) | 0.278 | 60% (3/5) | 66.7% (6/9) | 2/2 | 1.25 s |
| Groq | `whisper-large-v3` | no | 72.2% (13/18) | 0.278 | 80% (4/5) | 55.6% (5/9) | 0/2 | 0.43 s |

Key findings:

* **Google is strongest in this synthetic corpus**, especially with phrase
  hints: 88.9% exact and 88.9% word accuracy on clean audio, with zero
  no-speech false positives.
* **Google silently drops very short words** (`aap`, `pas`, `stop`, `help`).
  Padding inputs with one second of silence fixes this. That is an API
  behavior, not a microphone problem.
* **Groq prompts leak into negatives**: silence/noise produced “Kartonnen
  Madam.” and other prompt text on every prompt run. Do not enable a Groq
  prompt without an energy/VAD gate. The no-prompt Groq runs had zero
  no-speech false positives.
* **`whisper-large-v3` was not better than turbo** on these short utterances;
  it was slightly worse in this run. Model upgrade alone is not the answer.
* **`pas` was consistently transcribed as `pa`/`Pa?`** by both providers.
  `noot` became `nude`; these are examples for command aliases/confirmation and
  word-level grammar, not evidence that the microphone is broken.
* **Noisy/far conditions are harder** (Google prompt: 66.7% exact on `noisy`;
  most other variants 88.9%). The physical matrix and human voice will decide
  whether this matters for the box.
* **Clipping did not produce a clean signal-quality failure in this synthetic
  test**; the clipped files are still TTS-like. Do not use that as evidence
  about real clipping. The live capture peak of 0 dBFS remains a real concern.

The full matrix is in the ignored `stt-lab/results/` tree; the generated audio
is not committed.

## Real HAT/human results (2026-12-07)

The Pi was brought back with **PGA 32 (16 dB)**, AGC off. At 22 dB the ambient
floor was mean −9 dB / peak −2.2 dB; at 16 dB it was mean −31 dB / peak
−19.5 dB in the same room.

| Take | Raw peak | Result |
|---|---:|---|
| human “Ik zeg aap” | −5.6 dB | Google: “ik zeg aap”; Groq large-v3: “Ik zeg aap.”; turbo: “Ik zeg af.” |
| human “status” (quiet) | −20.0 dB | raw: Google “stalkers”, large “Start.”, turbo “Status”; after peak normalization: Google “status”, large “Status” |
| arcade “poes” | 0.0 dB (clipped) | Google: “poes”; Groq large and turbo: “Oeh.” |

Real sequential M5 turns against production:

* “Ik zeg aap.” → **accepted, 3 points**
* “status” → **correct score announcement**
* “poes” → **accepted, 4 points**
* arcade button “slang” → **accepted, 5 points**

Google Cloud STT was selected as the production provider because it was the
only one that recovered the clipped short word “poes”. Production now also
normalizes the peak to about −6 dBFS (bounded gain) before STT and pads Google
input to 1.6 s. Groq remains available via `STT_PROVIDER=groq`.

### Controlled human matrix (button-triggered, 2026-12-07)

The first attempt used Google TTS as an audible prompt. That was invalid for
lexical testing: the `nl-BE` voice mispronounced some words (for example
“noot” sounded like “noet”), so the speaker was repeating synthetic
pronunciation. Those captures are kept only as reference and are not used
below.

The valid matrix uses the **arcade button as the trigger**, no TTS prompt.
The operator reads a fixed list, presses/holds for each beep/LED blink, says
the word naturally, and releases. Production path: Google STT `nl-BE` with
phrase hints and peak normalization.

| Condition | Overall exact | Commands | Words | Phrases | No-speech FP |
|---|---:|---:|---:|---:|---:|
| Baseline, 20–30 cm, quiet | **17/18 (94.4%)** | 5/5 | 8/9 | 4/4 | 0/2 |
| 60 cm, quiet | **13/18 (72.2%)** | 5/5 | 7/9 | 1/4 | 0/2 |
| Thin cloth over HAT mics, 20–30 cm | **15/18 (83.3%)** | 5/5 | 7/9 | 3/4 | 0/2 |
| Background noise, 20–30 cm | **11/18 (61.1%)** | 4/5 | 5/9 | 2/4 | 0/2 |

Observed failure patterns:

* `uil` → “oh” in every condition; it is the persistent short-word failure.
* `noot` is correct in normal/button and 60 cm, but became “brood” with the
  cloth muffle; it had been wrong when repeating the TTS prompt because the
  prompt itself was mispronounced.
* Commands are robust in quiet conditions (5/5), but `pas` disappeared in
  noise.
* 60 cm also distorted longer phrases (“Ik zeg aap” → “zich af”, “Het woord
  is aap” → “zwarte schaap”); this is a real distance effect.
* There were **zero no-speech false positives** across the matrix.

Implications:

* Close-talk quiet play is viable: only one word failed repeatedly.
* Far-field and noisy conditions need either a carrier phrase (“Ik zeg …”),
  confirmation/retry, or a better microphone; changing the STT model alone is
  unlikely to make short isolated words reliable.
* Do not use synthetic TTS prompts for human lexical evaluation; use a visual
  list plus the physical button.

## Production model setting (2026-12-20)

Google `command_and_search` is now sent explicitly as the v1 model. On a replay
of the 18 human baseline-button clips this kept the previous 17/18 exact result,
with more confident short commands (`pas` reached confidence 0.956 instead of
0.599 under the default model). Re-tests of stronger channel selection, silence
trimming, 80 Hz high-pass filtering, `nl-NL`, and stronger phrase boosts did not
improve the result. The remaining repeated failure is `uil` -> “oh”; no model or
audio-preprocessing variant tested fixed it. That needs a carrier phrase
(“ik zeg uil”), a confirmation/retry, or different acoustics rather than another
model switch.

The model can be overridden with `GOOGLE_STT_MODEL`; use `default` to omit the
model parameter.

## The model bake-off on the real human matrix (2026-12-07)

The same baseline/60 cm/muffle/noise captures were sent to three providers. All
used the production peak normalization. Google V2 has no `nl-BE` support for
`latest_short`, so its column uses `nl-NL`.

| Condition | Google V1 (current) | Google V2 `latest_short` | OpenAI `gpt-4o-transcribe` |
|---|---:|---:|---:|
| Baseline | **17/18 (94.4%)** | 15/18 (83.3%) | **17/18 (94.4%)** |
| 60 cm | **13/18 (72.2%)** | 10/18 (55.6%) | 11/18 (61.1%) |
| Muffle | 15/18 (83.3%) | 14/18 (77.8%) | 15/18 (83.3%) |
| Noise | 11/18 (61.1%) | 10/18 (55.6%) | **14/18 (77.8%)** |
| No-speech FP | **0/2** | **0/2** | **2/2** |

OpenAI was run with the short prompt
`Nederlandse woorden: status, pas, stop, help, aap, beer, hond, poes, uil, zebra.`
It recovered all nine baseline words, including `uil`, but it echoed the prompt
on both negative clips. Without that prompt, OpenAI drifted into other languages
(“stop” → Russian, “poes” → “Us”), so a language anchor is required.

Google V2 is not the answer for this locale: `nl-BE` is unsupported for the
available short/long models, and the `nl-NL` result was worse than V1 on three
of four conditions.

Approximate monthly cost at 200 minutes of audio:

* Google V1: roughly $2–4/month after the free allowance.
* OpenAI `gpt-4o-transcribe`: roughly $1–2/month.
* The test API usage is negligible.

Cost is not the deciding factor. Accuracy and no-speech behavior are.

Decision: **keep Google V1 as production**. OpenAI is only a possible
experimental fallback if a real VAD/no-speech gate is added; Google V2 is not
recommended for this project. The lab adapters support all three without
touching the production `/v1/turn` path.

The OpenAI key is read from
`/home/vic/.config/madam/openai.key` (mode 600) or `OPENAI_API_KEY`; neither is
kept in the repository. Remove or revoke the key after experimentation if it is
no longer needed.

## Decision gates

Normal use at about 30 cm in a quiet room:

* command exact match ≥ 95%,
* game-word exact match ≥ 90%,
* no-speech false positives < 2%,
* p95 latency < 2.5 s,
* no wrong game action without confirmation.

If the best model plus a fixed capture gain and prompt still misses these,
test the HAT acoustics with the physical matrix before changing hardware. The
next production-side steps are described in `docs/voice-assistant-plan.md` and
the main roadmap.
