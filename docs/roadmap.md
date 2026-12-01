# Roadmap: OS, audio stack, service design

## 1. OS: stay on bookworm, update, don’t reinstall

**Recommendation: keep the current Raspberry Pi OS 64-bit bookworm install and
bring it up to date.** Reasons:

* It already boots, has working Wi-Fi and SSH, and the SD card has 20 GB free.
* A reinstall means physical SD-card work and losing the 2024 setup for no
  functional gain; Bookworm is still the supported stable Raspberry Pi OS base
  for a Pi 3 and is security-supported through the LTS window.
* A remote `bookworm → trixie` dist-upgrade over Wi-Fi is the one change most
  likely to leave the box unreachable. If a newer base is wanted later, do it
  with physical access and a spare SD card (keep the current card as rollback).

Update sequence (after this night’s first pass, which hit stale indexes):

```bash
sudo apt-get update
sudo apt-get -y upgrade
sudo apt-get -y autoremove
sudo apt-get -y clean
vcgencmd get_throttled          # 0x0 = no undervoltage/throttling
sudo reboot                     # only after checking /var/run/reboot-required
```

Optional diet later (only if this becomes a dedicated appliance): remove
Chromium/VLC/CUPS/LibreOffice, `apt-get install --no-install-recommends`
what is needed, disable `lightdm`, bluetooth, avahi if unused. Expect to
recover 2–4 GB and shorter updates. Not urgent.

Kernel/firmware are now **6.12.115 + raspi-firmware 2026-09-15** (the upgrade
crossed from the May-2024 6.6.31 kernel). `rpi-update` is **not** recommended
(unstable firmware branch). The nightly 04:00 reboot cron fired during the
first upgrade; stop that timer before doing another long upgrade.

## 2. Audio stack: PipeWire with explicit names

The system runs PipeWire 0.3.65 + WirePlumber (the bookworm default). Keep it:

* it survives hot-plug of the USB adapter and mixes playback/capture;
* `pw-record` / `pw-play` / `wpctl` are already installed and work;
* Python can use `sounddevice`/PortAudio through the ALSA→PipeWire plugin, or
  simply call `pw-record`/`pw-play`.

Rules for new code:

* Address devices **by name**, never by card number:
  * mic: `alsa_input.usb-C-Media_Electronics_Inc._USB_Audio_Device-00.mono-fallback`
    (or ALSA `plughw:CARD=Device`)
  * speaker: `alsa_output.platform-bcm2835_audio.stereo-fallback`
    (or ALSA `plughw:CARD=Headphones`)
* The 2024 `/etc/asound.conf` (both defaults → card 1) is **gone** (backup at
  `/etc/asound.conf.2024.bak`). ALSA’s default now goes through PipeWire, so
  `arecord`/`aplay`/`mpg123` follow the PipeWire default source/sink. Verified
  on 2026-11-30.
* Keep `wpctl set-default 68` (Pi jack) as the default sink. Already done.
* Set the mixer once at boot (`PCM` around 0 dB, or −6 dB for headroom) instead
  of leaving it at −19.9 dB, otherwise speech will be quiet even with a good
  mic. Use `alsactl store` or a systemd oneshot.

Latency target: 16 kHz mono is plenty for STT; record at 48 kHz and downsample
with `ffmpeg`/`sox` only if a service requires it. Keep the raw take for
debugging when recognition fails.

## 3. Application layout: new project, old one as reference

```
~/voicekit/
  voicekit/__init__.py
  voicekit/hal.py        button, LED, recorder, player (hardware boundary)
  voicekit/pipeline.py   button → record → STT → LLM/agent → TTS → play
  voicekit/services/     groq.py, openai.py, google.py, piper.py, agent.py
  voicekit/config.py     TOML/env config: pins, device names, languages
  tests/                 pipeline tests with a FakeHAL (no hardware)
  systemd/voicekit.service
  requirements.txt
```

* **HAL first.** One module owns GPIO and audio. Everything else talks to it.
  This is what made the old prototype hard to test: `aiychatgpt.py` creates
  `Led`, `Button`, `CloudSpeechClient` and `OpenAI()` at import time, so you
  cannot run it without hardware and credentials.
* **Config, not constants.** Pins, device names, language (`nl-BE`), voice,
  model names and the API base URLs live in a TOML file. Nothing secret in
  git; secrets in `~/.config/voicekit/env` (mode 600).
* **State machine**: `IDLE → LISTENING → THINKING → SPEAKING → IDLE`, with the
  button as push-to-talk and as “interrupt/cancel” (the old code already had
  that idea). LED patterns: off / on / slow blink / fast blink.
* **systemd user unit** (like the old one), `Restart=always`, journal logging,
  `SupplementaryGroups=audio gpio`, and `Wants=sound.target`. Do not run as
  root. Reserve the pins: nothing else may export GPIO17/27.
* Keep a `--dry-run`/`--simulate` mode so the pipeline can be exercised on the
  workstation without a Pi.

## 4. Housekeeping and reliability

| Topic | Action |
|---|---|
| SSH | key auth works; after a few good logins set `PasswordAuthentication no` and keep a root console fallback |
| Secrets | rotate the leaked OpenAI key and the Google OAuth client; store only on the Pi, mode 600 |
| Firewall | `ufw allow 22/tcp; ufw enable` (no other inbound service needed) |
| Updates | `unattended-upgrades` for security updates; reboot window decided by Vic |
| Power | use a good 5 V/2.5 A supply; check `vcgencmd get_throttled` (bit 0 = under-voltage) |
| SD health | image the card after the setup works (`rpi-clone` to a second card, or `dd` from the workstation); SD cards die |
| Nightly reboot | root cron reboots at 04:00. For an always-on assistant, remove it or move to a weekly window |
| Network | add a DHCP reservation for the Pi’s MAC so `192.168.68.158` stays stable |
| Watchdog | systemd `Restart=always` is enough; optionally a health endpoint if a VPS service is added |

## 5. Order of work

1. Physical checks from `README.md` / `docs/hardware.md` (button, LED, tone,
   microphone). **Blocking** for everything audio.
2. Finish OS updates + reboot; re-check audio devices and defaults after the
   kernel/mixer changes.
3. Build `voicekit` HAL + a local loopback mode: button press records a WAV,
   LED shows state, a keypress/WAV playback returns it. No cloud yet.
4. Add STT → echo-back TTS. Measure latency and Dutch quality.
5. Add the LLM/agent step, then tools and memory.
6. Optional: wake word (openWakeWord), VAD (Silero), streaming, multiple
   personalities.
