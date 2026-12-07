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
