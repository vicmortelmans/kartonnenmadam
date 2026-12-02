# Kartonnen Madam — voice kit revival

Working notes for reviving the old Google AIY Voice Kit (“Kartonnen Madam”,
host `google`, `192.168.68.158`) and turning it into a voice terminal for a
remote LLM/agent.

Last session: **2026-11-30 / 2026-12-02**. Hardware revival notes are from
2026-11-30; the agent scaffold (M0/M1) was added on 2026-12-02. Items marked
“needs Vic” require ears, eyes or hands at the device.

## TL;DR

| Item | State on 2026-11-30 |
|---|---|
| Board | Raspberry Pi 3 Model B rev 1.2, 1 GB RAM, 28 GB SD card |
| OS | Raspberry Pi OS 64-bit **bookworm** (Debian 12), now kernel **6.12.115** after the 2026-11-30 upgrade |
| Network | Wi-Fi via the built-in `brcmfmac` (works now), `google.local`, SSH on |
| Button | GPIO **27**, input with pull-up; idle = high (released) |
| Button LED | GPIO **17**, output; idle = low (off) |
| Microphone | USB adapter `0d8c:0014` (C-Media / Unitek Y-247A); ADC confirmed working, mic path still under test |
| Speaker | USB adapter output → amplified speaker; Pi jack unused. “Speaker” mixer raised from −23 dB to ~0 dB |
| Old software | `aiychatgpt` user service was running; **stopped + disabled**, files kept |
| Updates | 532 packages upgraded, 94 new, 4 removed; `dpkg` clean, rebooted onto 6.12 |
| Audio routing | PipeWire 1.2.7; default sink pinned to the Pi jack by a WirePlumber rule |
| Agent | **M0–M2 live** on `vicstp` `http://192.168.68.131:8787`; Groq `gpt-oss-20b` (quality 120b), deterministic word game, SQLite, Docker |

## Quick start

From this workstation (SSH key auth is installed on the Pi; set `PI_PASSWORD`
only if you need the password fallback):

```bash
./tools/pi.py 'hostname; aplay -l'
ssh vic@google.local            # key auth was set up on 2026-11-30
```

Hardware self-test lives on the Pi at `/home/vic/km/hw_check.py`
(source: `tools/hw_check.py`):

```bash
ssh vic@google.local
/home/vic/km/hw_check.py pins            # pin states
/home/vic/km/hw_check.py led --blinks 5  # LED on GPIO17
/home/vic/km/hw_check.py button --seconds 15   # press the button while it watches
/home/vic/km/hw_check.py loop            # hold button, speak, release, hear it back
/home/vic/km/hw_check.py record --seconds 5    # mic level report
/home/vic/km/hw_check.py play --volume 0.4    # 440 Hz on the USB adapter output
/home/vic/km/hw_check.py play --path /home/vic/km/tts_test.wav --volume 0.8   # Dutch TTS
/home/vic/km/hw_check.py all             # everything in sequence
```

## Agent (M0–M2) — live on the LAN

A text-only agent is running on this workstation as a Docker container:

```bash
curl http://192.168.68.131:8787/v1/health
cd agent && docker compose ps
```

* Host: `vicstp` `192.168.68.131:8787`; SQLite in `agent/data/madam.db`.
* Auth: `Authorization: Bearer <MADAM_DEVICE_TOKEN>`; the dev token is in
  `agent/.env` (mode 600). Change it before exposing anything beyond the LAN.
* Game: last-letter word game, subject `dieren`/`fruit`/`landen`/`beroepen`.
* LLM: Groq `openai/gpt-oss-20b` (quality switch `gpt-oss-120b`) interprets
  free-form text via validated tools; the engine owns scores; narration has a
  safety check and falls back to deterministic Dutch.
* Docs: `docs/agent-architecture.md`, `docs/word-game.md`, `agent/README.md`.
* Tests: `cd agent && python3 -m pytest` (23 passing in the dev venv).
* Next: M3 STT/TTS, M4 speaker ID, M5 Pi client.

## Layout

```
README.md                 this file, status + what to do next
docs/hardware.md          wiring, pins, audio devices, measurements, test plan
docs/revival-log.md       chronological log of what was done this night
docs/roadmap.md           OS/software plan and housekeeping decisions
docs/upgrade-recovery.md  what was upgraded and how to recover if it bricks
docs/voice-assistant-plan.md   STT/LLM/TTS architecture, services, costs, phases
docs/agent-architecture.md     agent deployment, Groq policy, milestones
docs/word-game.md              last-letter word game rules and API
tools/pi.py               run a command on the Pi over SSH (paramiko)
tools/hw_check.py         hardware self-test, runs on the Pi
agent/                    FastAPI agent + SQLite + tests + Docker (M0/M1)
examples/voicekit.toml    proposed config for the future voicekit app
```

## What was found (short version)

* The Pi is healthy: Bookworm 64-bit on a 28 GB card, 20 GB free, 43 °C,
  booted with a desktop install present but `multi-user.target` as default
  (so it boots to a console, not to X).
* `aiychatgpt.service` (user unit) was still enabled and running. It is the
  2024 prototype: button on GPIO27, LED on GPIO17, Google STT/TTS + OpenAI
  `gpt-3.5-turbo`, audio via `arecord`/`mpg123`. It was stopped and disabled
  so the pins and audio devices are free; the code and venv are untouched in
  `~/aiychatgpt`.
* The USB adapter is the microphone (`card 2`, “Device”). It also has a
  playback side, but nothing is connected to it as far as we know.
* Cloud credentials were tested: the **OpenAI key is revoked** (HTTP 401), but
  the Google service account still works. Google STT (`nl-BE`) and TTS
  (`nl-BE`) completed a synthetic round trip
  (“Hallo dit is een test van de kartonnen madame”). A Dutch TTS test WAV is
  waiting at `/home/vic/km/tts_test.wav` for the speaker check.
* Playback to the Pi’s 3.5 mm jack works from the software side (PipeWire
  reports no errors). The old `/etc/asound.conf` was removed: it forced the
  ALSA default to card 1, which broke default capture; ALSA now routes through
  PipeWire, so `arecord`/`aplay`/`mpg123` defaults match the hardware.
* **Capture measured only −73 dB mean / −61 dB peak** over several takes
  (mono and stereo, AGC on and direct ALSA). That is consistent with the
  converter’s noise floor, but also with a healthy low-gain mic in a silent
  room at night. A 440 Hz tone played through the speaker was not picked up
  either (−81 dB in the 440 Hz band), but the analog pot may have been at zero.
  A spoken test and a cable loopback are needed to tell “quiet room” from “dead
  input”.
* The tone may simply have been inaudible: the analog volume pot is in the
  chain and its position is unknown, and the Pi mixer was at −19.9 dB.
* Security note: the old OpenAI key in `~/.env` is **already revoked**
  (HTTP 401) and also appears in `home.org_archive`; it just needs replacing,
  not rotating. The Google service-account key (`~/cloud_speech.json`) and OAuth
  client secret (`~/assistant.json`) still work and are sensitive — keep them
  mode 600 (done) and rotate if this box leaves the house. `ufw` and
  `unattended-upgrades` are not installed yet.

## Needs Vic (next session, ~15 minutes)

1. **Photo of the wiring**: GPIO header → button (4 wires), GPIO header →
   volume PCB (2 wires), USB adapter jacks, speaker jack. This settles the pin
   map and what the 2-wire “volume control” actually is (power for an amp
   board? a pot?).
2. Run `hw_check.py led --blinks 5` and say whether the button light blinks.
3. Run `hw_check.py button --seconds 15` and press the button a few times.
4. Turn the volume pot to a normal level, run
   `hw_check.py play --volume 0.2` and say whether the 440 Hz tone is heard
   (and whether the hiss changes with the pot).
5. Record 5 s while speaking: `hw_check.py record --seconds 5`. If it stays at
   −60 dB, try another mic/headset, check that the plug is in the **mic** jack,
   try TRS vs TRRS, and (best isolation) connect a 3.5 mm cable from the
   adapter’s output to its mic input and play a quiet tone — see
   `docs/hardware.md`.

Everything else can be prepared remotely while waiting for that.
