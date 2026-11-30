# Kartonnen Madam — voice kit revival

Working notes for reviving the old Google AIY Voice Kit (“Kartonnen Madam”,
host `google`, `192.168.68.158`) and turning it into a voice terminal for a
remote LLM/agent.

Last session: **2026-11-30**, remote only (Vic asleep). Nothing is final; the
items marked “needs Vic” require ears, eyes or hands at the device.

## TL;DR

| Item | State on 2026-11-30 |
|---|---|
| Board | Raspberry Pi 3 Model B rev 1.2, 1 GB RAM, 28 GB SD card |
| OS | Raspberry Pi OS 64-bit **bookworm** (Debian 12), kernel 6.6.31 |
| Network | Wi-Fi via the built-in `brcmfmac` (works now), `google.local`, SSH on |
| Button | GPIO **27**, input with pull-up; idle = high (released) |
| Button LED | GPIO **17**, output; idle = low (off) |
| Microphone | USB audio adapter `0d8c:0014` (C-Media / Unitek Y-247A), capture **silent** |
| Speaker | On-board 3.5 mm jack, ALSA card 1 `Headphones`; software playback OK |
| Old software | `aiychatgpt` user service was running; **stopped + disabled**, files kept |
| Updates | 141 packages pending; upgrade run started this night |
| Audio routing | PipeWire default sink was the USB adapter; **changed to the Pi jack** |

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
/home/vic/km/hw_check.py play --volume 0.15    # 440 Hz test tone on the Pi jack
pw-play /home/vic/km/tts_test.wav        # real Dutch TTS sentence on the speaker
/home/vic/km/hw_check.py all             # everything in sequence
```

## Layout

```
README.md                 this file, status + what to do next
docs/hardware.md          wiring, pins, audio devices, measurements, test plan
docs/revival-log.md       chronological log of what was done this night
docs/roadmap.md           OS/software plan and housekeeping decisions
docs/voice-assistant-plan.md   STT/LLM/TTS architecture, services, costs, phases
tools/pi.py               run a command on the Pi over SSH (paramiko)
tools/hw_check.py         hardware self-test, runs on the Pi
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
  reports no errors), and the old `/etc/asound.conf` already defaults ALSA
  playback to card 1.
* **Capture measured only −73 dB mean / −61 dB peak** over several takes
  (mono and stereo, AGC on and direct ALSA). That is the converter’s noise
  floor, not a room with a live microphone. A 440 Hz tone played through the
  speaker was not picked up either (−81 dB in the 440 Hz band). So either the
  mic does not reach the ADC (plug/wiring/bias) or the speaker path is silent
  at the same time; the acoustic loopback test cannot distinguish the two
  without ears at the device.
* The tone may simply have been inaudible: the analog volume pot is in the
  chain and its position is unknown, and the Pi mixer was at −19.9 dB.
* Security note: the old OpenAI key in `~/.env` also appears in
  `home.org_archive`, and the Google OAuth client secret sits in
  `~/assistant.json`. Rotate/revoke before putting this device back on the
  network as an always-on assistant.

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
   −60 dB, try another mic, check that the plug is in the **mic** jack (not
   line/headphone), and check whether the adapter expects a TRS or TRRS mic.

Everything else can be prepared remotely while waiting for that.
