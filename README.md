# Kartonnen Madam — voice kit revival

Working notes for reviving the old Google AIY Voice Kit (“Kartonnen Madam”,
host `google`, `192.168.68.158`) and turning it into a voice terminal for a
remote LLM/agent.

Last session: **2026-12-03**. The ReSpeaker 2-Mics Pi HAT V2.0 is now the
audio path: HAT mics and JST speaker are working, the old USB adapter is out,
and the new 5.1 V/2.5 A supply reads `throttled=0x0`. The arcade button is on
GPIO27 and its LED on GPIO22; both are physically tested.

## TL;DR

| Item | State on 2026-12-03 |
|---|---|
| Board | Raspberry Pi 3 Model B rev 1.2, 1 GB RAM, 28 GB SD card |
| OS | Raspberry Pi OS 64-bit **bookworm** (Debian 12), kernel **6.12.115** |
| Network | Wi-Fi via the built-in `brcmfmac`, `google.local`, SSH key auth |
| Audio HAT | **ReSpeaker 2-Mics Pi HAT V2.0**, direct on the 40-pin header |
| Microphone | HAT mics, card `seeed2micvoicec`; capture works, acoustic loopback transcribed |
| Speaker | HAT JST amplifier → AIY speaker; `PCM 127 / Line DAC 105 / Line 7` |
| Button | Arcade **GPIO27**, active low; HAT button GPIO17 also present |
| LED | Arcade **GPIO22**; GPIO26 is HAT `AUD_RST` and must not be used |
| Power | new **5.1 V/2.5 A** supply; `throttled=0x0`, 45–46 °C under playback |
| Audio routing | PipeWire default sink **and** source both point at the HAT |
| Old software | `aiychatgpt` user service stopped + disabled; files kept |
| Agent | **M0–M6 + assistant mode live** on `vicstp` `http://192.168.68.131:8787`; Groq `gpt-oss-20b` (quality 120b), deterministic word game, SQLite, Docker, Google Cloud STT `nl-BE` + Google Chirp3 TTS + `/v1/turn` + `/v1/assistant`, local speaker ID, Pi PTT client, rotated token/backups |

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
KM_BUTTON_PIN=27 KM_LED_PIN=22 /home/vic/km/hw_check.py pins
KM_BUTTON_PIN=27 /home/vic/km/hw_check.py button --seconds 15
KM_LED_PIN=22 /home/vic/km/hw_check.py led --blinks 3
/home/vic/km/hw_check.py record --seconds 5    # HAT mics + level report
/home/vic/km/hw_check.py play --path /home/vic/km/tts_test.wav --volume 0.8
KM_BUTTON_PIN=27 /home/vic/km/hw_check.py loop
/home/vic/km/hw_check.py all             # everything in sequence
```

The HAT audio defaults are `plughw:CARD=seeed2micvoicec` with 2 channels. For
the old USB adapter, set `KM_MIC_DEVICE`/`KM_OUT_DEVICE=plughw:CARD=Device` and
`KM_MIC_CHANNELS=1`; for the old AIY button/LED set `KM_BUTTON_PIN=27
KM_LED_PIN=17`.

## Pi client (M5)

The push-to-talk client lives at `/home/vic/km/madam_client.py` (source:
`tools/madam_client.py`):

```bash
export MADAM_BASE_URL=http://192.168.68.131:8787
export MADAM_DEVICE_TOKEN=...
/home/vic/km/madam_client.py --new-game --players Vic
/home/vic/km/madam_client.py                 # hold arcade button GPIO27, speak
WAV playback lights the arcade LED on GPIO22; the LED is also on while recording.
/home/vic/km/madam_client.py --once
/home/vic/km/madam_client.py --file /tmp/status.wav   # test without the button
/home/vic/km/madam_client.py --record-seconds 3       # fixed test recording
/home/vic/km/madam_client.py --text status            # text-only agent call
/home/vic/km/madam_client.py --identify               # optional M4 speaker ID
```

The client remembers the game in `~/.local/state/madam/game.json`, records
with `arecord` while **GPIO27** is held, calls `/v1/turn`, prints the transcript
and reply, and plays the returned WAV. The LED on **GPIO22** is lit while
recording and playing. Do not use GPIO26 (HAT AUD_RST) or GPIO17 (HAT button)
for the LED.

## Agent (M0–M6 + assistant mode) — live on the LAN

A text **and voice** agent is running on this workstation as a Docker
container:

```bash
curl http://192.168.68.131:8787/v1/health
cd agent && docker compose ps
```

* Host: `vicstp` `192.168.68.131:8787`; SQLite in `agent/data/madam.db`.
* Auth: `Authorization: Bearer <MADAM_DEVICE_TOKEN>`; the rotated token is in
  `agent/.env` (mode 600) and `/home/vic/km/madam.env` on the Pi (mode 600).
* Game: last-letter word game, subject `dieren`/`fruit`/`landen`/`beroepen`.
* LLM: Groq `openai/gpt-oss-20b` (quality switch `gpt-oss-120b`) interprets
  free-form text via validated tools; the engine owns scores; narration has a
  safety check and falls back to deterministic Dutch.
* Voice: `POST /v1/turn` takes a WAV, runs Google Cloud STT (`nl-BE`), calls
  the game agent, and returns Google Chirp3 TTS audio. `STT_PROVIDER=groq`
  switches to Whisper `whisper-large-v3`. Transcript/reply are
  percent-encoded in `X-Madam-*` headers; WAVs are cached under
  `agent/data/tts`.
* Assistant: `POST /v1/assistant` (text) and `/v1/assistant/turn` (WAV in/out)
  provide persistent sessions, time/date/help/repeat tools, short Dutch Groq
  chat replies, and read-only SearXNG web search/page fetching via the local
  service. A scoped `/workspace/skills` store supports declarative drafts,
  activation, and an audit log. The Pi selects it with `--mode assistant`.
* Speaker ID: local WeSpeaker VoxCeleb ResNet34 (256-D, model under
  `agent/models`, mounted at `/models`), enroll/identify/list/delete endpoints,
  explicit consent, no raw audio stored, threshold 0.80.
* Google credentials: `agent/secrets/cloud_speech.json`, mounted read-only at
  `/secrets`; never baked into the image.
* Docs: `docs/agent-architecture.md`, `docs/word-game.md`, `agent/README.md`.
* Tests: `cd agent && .venv/bin/python -m pytest` **36 passing**.
* Pi client: `tools/madam_client.py` deployed at `/home/vic/km/madam_client.py`;
  push-to-talk, `/v1/turn`, WAV playback, saved game, optional speaker ID.
* Next: host UFW/sleep hardening with sudo, static DHCP reservations on the
  router, and the arcade button/LED end-to-end loop; then M7 VPS migration.

## Layout

```
README.md                 this file, status + what to do next
docs/hardware.md          wiring, pins, audio devices, measurements, test plan
docs/revival-log.md       chronological log of what was done this night
docs/roadmap.md           OS/software plan and housekeeping decisions
docs/upgrade-recovery.md  what was upgraded and how to recover if it bricks
docs/voice-assistant-plan.md   STT/LLM/TTS architecture, services, costs, phases
docs/agent-architecture.md     agent deployment, Groq policy, milestones
docs/stt-evaluation.md         host STT lab: fixtures, acoustic variants, scoring
docs/demo.md                  demo walkthrough: text, voice, game, barge-in
docs/skills.md                bounded skill workspace and draft→active lifecycle
docs/word-game.md              last-letter word game rules and API
tools/pi.py               run a command on the Pi over SSH (paramiko)
tools/hw_check.py         hardware self-test, runs on the Pi (HAT defaults)
tools/madam_client.py     M5 push-to-talk client, runs on the Pi
tools/stt_lab.py          host-only STT fixture/simulation/scoring lab
tools/stt_corpus.json     fixed Dutch STT evaluation corpus
tools/acoustic_capture.py physical Pi capture with button/beep trigger
tools/human_stt_eval.py  score a physical capture directory
tools/backup_agent.py     SQLite backup + integrity check + 30-day prune
tools/harden_host.sh      UFW LAN-only rules + mask sleep targets (sudo)
tools/respeaker-2mic-v2_0-overlay.dts   HAT overlay with codec supply links
agent/                    FastAPI agent + SQLite + tests + Docker (M0–M3)
examples/voicekit.toml    proposed config for the future voicekit app
examples/madam-client.env.example   Pi client defaults
```

## What was found (short version)

* The Pi is healthy: Bookworm 64-bit on a 28 GB card, kernel 6.12.115,
  booting to console. The new 5.1 V/2.5 A supply reads `throttled=0x0`.
* **The ribbon cable was the killer.** With the HAT on the old ribbon, the
  TLV320AIC3104 never answered on I2C, capture failed, and the kernel logged
  `-121` NAKs. Mounting the HAT **directly** on the 40-pin header fixed it.
* The V2.0 overlay is installed and extended with the codec supply links
  (AVDD/IOVDD/DRVDD 3.3 V, DVDD 1.8 V); source in
  `tools/respeaker-2mic-v2_0-overlay.dts`. `AUD_RST` is driven by the HAT and
  is left alone.
* **HAT audio works:** card `seeed2micvoicec`; 2-channel capture; JST speaker
  on the `LINE` output. Comfortable persisted settings are
  `PCM 127 / Line DAC 105 / Line 7 (unmuted)`; capture PGA is **16 dB**
  (22 dB was hot: ambient peak −2.2 dB). At 16 dB a quiet room was mean −31 dB /
  peak −19.5 dB, and normal speech peaked around −6 dB.
* **End-to-end proof:** an acoustic loopback (TTS through the JST speaker,
  recorded by the HAT mics) transcribed via Google STT as
  “Dit is een test van de kartonnen madame”.
* PipeWire default sink **and** source now point at the HAT; `pw-play` and
  `arecord -D default` both work. Mixer and default nodes survived a reboot.
* The arcade button is wired to **GPIO27** (tested: 10 press/release events)
  and its LED to **GPIO22** (tested: 3 blinks; the client drives it while
  recording and playing). GPIO26 is the HAT codec `AUD_RST`; never use it for
  the LED. GPIO17 is the HAT button and can be an input, never an LED output.
  A stacking header/breakout is used to reach the arcade pins.
* `aiychatgpt.service` remains stopped and disabled; its files/venv are kept.
* Cloud credentials: the **OpenAI key is revoked** (HTTP 401); the Google
  service account still works for STT/TTS `nl-BE`. Keep `cloud_speech.json`
  mode 600; `ufw`/`unattended-upgrades` are still not installed.

## Needs Vic (next steps)

1. The arcade button (GPIO27) and LED (GPIO22) are physically tested; the M5
   client records, calls `/v1/turn`, and plays the reply. Production STT is now
   Google Cloud `nl-BE` with phrase hints and peak normalization; real human
   turns (“Ik zeg aap”, “status”, “poes”, “slang”) all succeeded. The host STT
   lab remains in `docs/stt-evaluation.md`; continue with more speakers/rooms.
2. Make the JST speaker connection permanent once the provisional wiring is
   confirmed (it already sounds comfortable and clear).
3. M3/M4/M5 are done. M6 hardening is in progress: token rotated, LAN-only
   Docker bind, Pi env file and backup cron done; UFW/sleep need host sudo and
   static DHCP leases need the router.
4. Host UFW/sleep hardening and router reservations; then M7 VPS migration.

Everything else can be prepared remotely.
