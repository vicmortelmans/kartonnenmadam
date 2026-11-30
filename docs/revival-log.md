# Revival log

## 2026-11-30, night session (remote)

### Access and inventory

* `ping 192.168.68.158` → up. Only SSH open (22/tcp); no web/VNC.
* No `sshpass` locally, so `tools/pi.py` uses **paramiko** with the password.
* Host facts:

```
hostname            google
model               Raspberry Pi 3 Model B Rev 1.2
kernel              6.6.31+rpt-rpi-v8  (aarch64, 64-bit)
OS                  Debian GNU/Linux 12 (bookworm)
memory              907 MiB total, 199 MiB swap
disk                /dev/mmcblk0p2, 28 GB, 7.0 GB used, 20 GB free
temperature         43.5 °C
uptime              17 min at first contact
default target      multi-user.target (desktop installed, lightdm enabled)
network             192.168.68.158/24 on wlan0 (brcmfmac), avahi active
```

Wi-Fi is the internal chip, not a USB dongle: `lsusb` shows only the audio
adapter and the SMSC hub/ethernet. The 2024 note about broken built-in Wi-Fi
is no longer true.

* Added this workstation’s ED25519 key to `~/.ssh/authorized_keys`; key login
  now works (`ssh vic@google.local`, once a config alias is added).

### Old voice-kit software

`systemctl --user list-unit-files` showed `aiychatgpt.service` **enabled and
active** (PID 793, started at boot). It is the September 2024 prototype:

* `Led(channel=17)`, `Button(channel=27)`, `aiy.cloudspeech.CloudSpeechClient`
* Google Cloud STT (`nl`) and TTS (`nl-BE`), OpenAI `gpt-3.5-turbo`
* plays MP3s with `mpg123`, records via `arecord`/`aiy.voice.audio`
* credentials: `~/.env` (`OPENAI_API_KEY` present), `~/assistant.json`
  (OAuth client, project `keen-inscriber-190216`), `~/cloud_speech.json`
* venv `~/aiychatgpt/env` with `openai 1.17.1`, `google-cloud-speech 2.26.0`,
  `google-cloud-texttospeech 2.17.2`, `RPi.GPIO 0.7.1`, `grpcio 1.66.1`

It was stopped and disabled so it no longer owns GPIO17/27 or the audio
devices. Files and venv untouched:

```bash
systemctl --user stop aiychatgpt
systemctl --user disable aiychatgpt
# → Removed /home/vic/.config/systemd/user/default.target.wants/aiychatgpt.service
```

### Audio

* Added `wpctl set-default 68`, because WirePlumber’s default sink was the USB
  adapter (`Audio Adapter … Analog Stereo`) instead of the Pi jack
  (`Built-in Audio Stereo` = `bcm2835 Headphones`).
* Mic tests (see `docs/hardware.md` for the table): capture is at the noise
  floor, −73 dB mean / −61 dB peak, and a 440 Hz acoustic loopback test found
  nothing. The ADC works, but no microphone signal arrives.
* Playback to the jack accepted a generated 440 Hz WAV without error; whether
  it was audible cannot be checked remotely. The mixer was left at its
  original −19.9 dB and the sink volume restored to 0.40 after the test.

### Cloud credentials (tested from the Pi)

* OpenAI: `GET /v1/models` with `OPENAI_API_KEY` from `~/.env` returned **401
  Incorrect API key** — the 2024 key is revoked. A new key is required for any
  OpenAI route.
* Google: `~/cloud_speech.json` is a service account
  `voice-credentials@keen-inscriber-190216.iam.gserviceaccount.com`. It still
  works:
  * TTS `nl-BE` synthesized 2.8 s of speech (23 KB MP3 / 90 KB 16 kHz WAV);
  * STT `nl-BE` transcribed that synthetic clip back as
    “Hallo dit is een test van de kartonnen madame”.
* The WAV is kept at `/home/vic/km/tts_test.wav` so the speaker can be tested
  with a real Dutch sentence.
* `~/assistant.json` (OAuth client for the same project) is untouched.

### Old recordings

`/home/vic/aiychatgpt/aiy/test.wav` contains loud audio (max −6.5 dB), but
`/home/vic/test.wav` (8.25 s, 44.1 kHz, Sep 2024) is at −73 dB mean / −45 dB
peak. That looks like a recording made with the same dead mic path, i.e. this
may not be a new failure. Not conclusive, but worth knowing.

* Added `tools/hw_check.py`, deployed to `/home/vic/km/hw_check.py`.
  It supports `pins`, `led`, `button`, `record`, `play` and `all`.
* `hw_check.py pins` confirms:

```
17: op -- -- | lo // GPIO17 = output
27: ip    -- | hi // GPIO27 = input
LED    GPIO17 = 0 (output)
BUTTON GPIO27 = 1 (input, 1 = released)
```

Only a human can confirm that the LED lights and that pressing the button
pulls GPIO27 low.

### Package updates

`apt list --upgradable` reported **141 packages**, including Chromium 126,
bluez, cups, GTK, wpasupplicant and `libc-bin`. Started:

```bash
sudo env DEBIAN_FRONTEND=noninteractive apt-get -y \
  -o Dpkg::Options::=--force-confdef \
  -o Dpkg::Options::=--force-confold upgrade
# log: /var/log/km-upgrade.log
```

Some downloads returned 404 because the apt indexes were last refreshed long
ago (they point at versions that have since been superseded on the mirror).
Those individual fetches fail, the rest continues. **After the run finishes:
`sudo apt-get update && sudo apt-get -y upgrade` again**, then
`sudo apt-get -y autoremove`, then reboot at a convenient moment
(`/var/run/reboot-required` will appear if the kernel/libc were replaced).
A full dist-upgrade to trixie was *not* attempted: remote-only access over
Wi-Fi makes a release upgrade an unnecessary risk; bookworm is still supported.

### Housekeeping observed, not changed

* Secrets were world-readable: `.env`, `assistant.json`, `cloud_speech.json`
  and `.msmtprc` are now mode 600. The credentials themselves still need
  rotating (see README).
* `ufw` and `unattended-upgrades` are **not installed**; install them after the
  release upgrade settles.
* `urbackupclientbackend` is active, so an old backup client still runs — check
  its config before relying on it.

* root cron has `0 4 * * * /sbin/shutdown -r +5` — the Pi reboots every night
  at 04:00. Fine for a hobby box, questionable for an always-listening
  assistant; decide later.
* `lightdm` is enabled but the default target is `multi-user`, so no GUI at
  boot. Good for a headless appliance; leave it.
* Desktop packages (Chromium, VLC, CUPS, LibreOffice?) are still installed and
  eat SD space/update time. Could be removed if this becomes a dedicated
  appliance, but that is a bigger cleanup.
* Google Drive (`google-drive-ocamlfuse`) is disabled, urbackup client was
  installed in 2024 — check whether it still runs before relying on it.
* Secrets: the old OpenAI key is in `~/.env` **and** in `home.org_archive`;
  the Google OAuth client secret is in `~/assistant.json`. Both should be
  rotated/revoked before the device becomes an always-on networked assistant.

### The ChatGPT share

The shared conversation (`chatgpt.com/share/6b0df4c1-…`, title “Compare STT TTS
Options”) was rendered with a headless browser because the page is
JavaScript-only. Its advice: keep the Pi thin (capture, button, playback),
offload STT/LLM/TTS; record-then-upload first, add streaming/VAD/wake word
later; hybrid VPS + cloud STT + local Piper TTS. That is broadly the plan in
`docs/voice-assistant-plan.md`, with a few corrections (Piper on a Pi 3 is not
free latency-wise; a VPS is optional for a first version).
