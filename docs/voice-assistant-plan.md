# Voice assistant / game plan

Goal: a working voice interface on the Pi for a **voice-controlled game** and,
more generally, a terminal to a remote LLM/agent. The Pi stays thin; the heavy
lifting is remote. Push-to-talk via the console button is the baseline; a wake
word is an optional later upgrade.

## Architecture options

**A. Pi talks directly to cloud APIs** (recommended first version)

```
button → record WAV → STT API → LLM/agent API → TTS API → play WAV
```

* No server to maintain, no extra latency hop, no VPS cost.
* API keys live on the Pi (`~/.config/voicekit/env`, mode 600). Acceptable for
  a home device on a trusted LAN, but anyone with the SD card has the keys.
* Easiest to debug: every stage can be run from the shell.

**B. Pi → small gateway on the VPS → APIs**

```
Pi → HTTPS (one token) → FastAPI on VPS → STT / LLM / agent / TTS → audio back
```

* Keys and agent/tool logic stay off the Pi; easy to add memory, tools,
  logging, rate limiting, multiple devices.
* Adds one network hop and something to keep patched.
* Good second step when tools/agents arrive, not needed for the first working
  voice loop.

**C. Fully local**

Whisper.cpp + small LLM + Piper on the Pi or on a CPU VPS. Attractive for
privacy/offline, but a Pi 3 (1 GB, Cortex-A53) is too slow for a pleasant
conversational loop. Keep it as an option for fixed game commands and for TTS.

## Pipeline, with the knobs that matter

| Stage | Baseline choice | Latency to expect | Notes |
|---|---|---|---|
| Capture | 16 kHz mono WAV (record at 48 kHz, downsample) | — | stop on button release or on silence (VAD) |
| STT | Groq Whisper large-v3-turbo | 0.3–1 s for 3–8 s audio | free tier ideal for prototyping |
| LLM / agent | cheapest current small model that handles Dutch | 0.5–2 s to first token | stream, speak sentence by sentence |
| TTS | Google Chirp3-HD `nl-BE` or Piper `nl_BE` | 0.3–1 s per sentence (cloud) | cache fixed game lines |
| Playback | `pw-play` to the Pi jack | — | sentence queue, barge-in cancels it |

Total for a short question: roughly **2–4 s** end to end. For a game that is
too slow for reflex actions — see the game section.

### STT options (prices checked 2026-11-30; verify before committing)

| Service | Free / trial | Paid | Dutch |
|---|---|---|---|
| **Groq** Whisper large-v3-turbo | free API tier | ≈ $0.04 / audio hour (per the shared chat) | yes (Whisper) |
| **OpenAI** `gpt-4o-mini-transcribe` | none | $0.003 / min | yes |
| OpenAI `gpt-transcribe` / `whisper-1` | none | $0.0045 / $0.006 per min | yes |
| **Google Cloud STT v1** | 60 min/month | $0.024/min (no logging), $0.016 (with) | yes, `nl-BE` |
| Deepgram / AssemblyAI | promotional credits | usage-based | yes |
| Local `faster-whisper` on a VPS | free | VPS cost | small models OK, CPU only |

5–10 minutes of speech per day is 150–300 minutes/month. Groq’s free tier or
Google’s 60 free minutes cover a lot of that; paid overage is cents.

### TTS options

| Service | Free / trial | Paid | Dutch quality |
|---|---|---|---|
| **Piper** (local: `nl_BE` nathalie/rdh, `nl_NL` mls/pim/ronnie) | free | — | good; CPU cost on a Pi 3 |
| **Google TTS** `nl-BE` Chirp3-HD | 1 M chars/month | $30 / 1 M chars | excellent, many voices |
| Google Standard/WaveNet `nl-BE` | 4 M chars/month | $4 / 1 M chars | decent |
| Google Neural2 | 1 M chars/month | $16 / 1 M chars | good |
| **OpenAI** `gpt-4o-mini-tts` | none | $12 / 1 M audio tokens + $0.60 / 1 M text tokens | good, multilingual |
| OpenAI `tts-1` | none | $15 / 1 M chars | good |
| ElevenLabs | small free quota | subscription | very good, but a subscription |

At ~30 k characters/month (10 min of speech/day) Google Chirp3-HD stays inside
the free million characters. That is the lowest-effort high-quality `nl-BE`
option, and the Google project/credentials already exist.

### LLM / agent options

* **Free tiers**: Google Gemini Flash, Groq-hosted Llama-class models,
  OpenRouter’s free models. Enough for chit-chat and simple tools.
* **Cheap paid**: the current “mini” tier from OpenAI/Anthropic/Google. For a
  voice assistant, a small fast model beats a smart slow one.
* **Self-hosted on a VPS**: only worth it with a GPU; CPU-only inference is
  slower than the cloud for anything conversational.
* **Agent frameworks**: don’t start with one. A plain loop with a system
  prompt, a message history and 3–6 explicit tools (calendar, to-do/org, news
  search, weather, home automation) covers most of it. Add MCP/tool calling
  once the voice loop is stable.

## Hardware recommendation (2026-12-01)

The current USB adapter is a fine **output** device now that its “Speaker”
mixer is at 100%, but its microphone input/preamp is the weak point. Options,
cheapest first:

1. **ReSpeaker Lite, no-XIAO version (SKU 107990273, USB firmware)** — the best
   fit for this box. XMOS XU316 with a dual digital mic array (far-field to
   ~3 m), hardware interference cancellation, acoustic echo cancellation,
   noise suppression and AGC; USB-C audio class (no kernel driver), 16 kHz max
   mic rate, 3.5 mm headphone/line output, **5 W speaker amplifier with a
   speaker connector**. Connect the original passive AIY speaker directly to
   the speaker connector, plug USB-C into the Pi, and you can drop both the
   cheap USB adapter and the GF1002 amplifier (and its hiss). The $29.90 kit
   includes a XIAO ESP32S3 and ships with **I2S** firmware — for a Raspberry Pi
   you want the cheaper standalone **no-XIAO** board with **USB** firmware.
   Seeed’s FAQ explicitly lists Linux/Raspberry Pi support.
2. **A used USB speakerphone** (Jabra Speak 410/510, Anker PowerConf S3,
   EMEET) — ~€30–60 used. Best plug-and-play voice UX (mic array + speaker +
   echo cancellation in one USB device), but it loses the cardboard-box look.
3. **Keep the current adapter + a known-good electret mic** — cheapest (€5–15),
   but the mono mic input and noisy preamp will remain the weak link. A phone
   headset mic is a useful test, not a long-term answer.
4. **WM8960-based Pi HATs** (ReSpeaker 2-Mic HAT, Waveshare WM8960) — neat on
   paper, but they need a kernel overlay/DKMS driver that is fragile on
   Raspberry Pi OS bookworm with kernel 6.12. Not recommended unless Seeed
   confirms support for this kernel.

Power: the Pi reported `throttled=0x50000` (under-voltage). Fix the 5 V supply
(2.5 A, short thick cable) and power any amplifier board from a separate 5 V
source. Under-voltage explains USB dropouts, reboots and possibly the PipeWire
playback hang; do this before buying more audio hardware.



Start with **A**, using:

* **STT: Groq Whisper turbo** (free tier, fast, OpenAI-compatible API);
* **LLM: a cheap current small model** (Gemini Flash free tier or the cheapest
  OpenAI mini model), Dutch system prompt;
* **TTS: Google Chirp3-HD `nl-BE`** first (free quota, best quality), with
  **Piper `nl_BE`** as the offline/zero-cost fallback and for cached game lines;
* **audio: PipeWire `pw-record`/`pw-play`**, devices by name, 16 kHz mono for
  STT;
* **button: push-to-talk**, LED = state (off/idle, on/listening,
  blink/thinking, pulse/speaking).

Keep every provider behind a small interface (`stt.py`, `tts.py`, `llm.py`) so
swapping Groq for Google or OpenAI is a config change, not a rewrite. That is
also the main lesson from the 2024 prototype: don’t wire one vendor into the
main loop.

A VPS gateway (option B) becomes worthwhile when the assistant gets tools,
memory or multiple clients. It is not needed to hear the first answer.

## Cost estimate (10 minutes of speech/day)

| Item | Monthly |
|---|---|
| STT, 300 min on Groq free tier / cheap paid | $0–0.20 |
| TTS, ~30 k chars on Google Chirp3-HD | $0 (inside 1 M free) |
| LLM, short answers with a mini model | $0.20–2 |
| VPS (optional gateway/Piper) | existing VPS, or $4–6 |
| **Total** | **≈ $0–3/month** |

## Game considerations

A voice-controlled game has different requirements from a chatbot:

* **Don’t put the LLM on the critical path for game actions.** Recognise a
  small command grammar locally (“links”, “rechts”, “spring”, “stop”, “ja”,
  “nee”, numbers) with a keyword/DTW matcher or a tiny on-device model; use the
  LLM only for dialogue, hints and free-form input. That keeps reflex latency
  under ~300 ms and works when the network hiccups.
* **Push-to-talk is fine for turns, bad for continuous play.** If the game
  needs hands-free, add a wake word (openWakeWord) plus Silero VAD, and keep a
  “game mode” where only the command vocabulary is listened for.
* **Barge-in**: the button must cancel speech immediately (kill the player,
  clear the TTS queue) and return to listening.
* **LED is the UI**: pattern should tell the player whether the device is
  listening, thinking, speaking or muted, without looking at a screen.
* **Cache audio**: fixed lines (“Goed gedaan!”, “Probeer opnieuw”) should be
  pre-synthesised WAVs on disk; only dynamic text goes to TTS.
* **Latency budget**: button release → command accepted < 300 ms; TTS start
  for a cached line < 100 ms; a cloud answer may take seconds without breaking
  the game if the game reacts immediately.
* **Volume**: the analog pot is in the chain; expose a software volume
  (`wpctl set-volume`) and document the pot position that gives a sane level.

## Phases

1. **Hardware proof** — button, LED, tone, mic (with Vic).
2. **Local loop** — `voicekit` HAL; button records a WAV, LED shows state,
   `pw-play` plays it back. No cloud. Validates the whole audio path.
3. **STT + echo TTS** — speak, see the transcript in the journal, hear the
   same text back. Measure latency and Dutch accuracy.
4. **LLM** — Dutch system prompt, conversation history, sentence-by-sentence
   TTS, button interrupt.
5. **Agent tools** — calendar/org, news search, weather, home automation; move
   the gateway to the VPS when this grows.
6. **Game mode** — local command grammar, cached lines, LED feedback, optional
   wake word; integrate with the actual game logic.
7. **Polish** — offline fallback (Piper), config UI, logging/metrics, OTA
   updates, SD-card backup.

## Notes on the shared ChatGPT conversation

The shared chat (“Compare STT TTS Options”, `chatgpt.com/share/6b0df4c1-…`)
recommends the same shape: thin Pi, record-upload first, streaming/VAD later,
hybrid VPS + Groq STT + Piper TTS. Three corrections:

1. **A VPS is optional for v1.** Direct cloud calls from the Pi are simpler;
   the VPS earns its place when there are tools/agents or several devices.
2. **Piper on the Pi 3 is not free in latency.** An `x_low` Dutch voice may run
   near real time on a Pi 3, but a `medium` one will lag. Test before choosing
   it as the only TTS; Google’s free Chirp3 quota is the safer default.
3. **Don’t carry over `gpt-3.5-turbo`.** Use whatever the current cheap
   small model is; model names age faster than this document.

