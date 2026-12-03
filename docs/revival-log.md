## 2026-12-01, after the nightly reboot

The Pi has a root cron entry `0 4 * * * /sbin/shutdown -r +5`, so it rebooted at
04:06 **while `dpkg` was still finishing**. It came back on the new kernel
(6.12.115+rpt-rpi-v8) with SSH and Wi-Fi intact. The only packages left
unconfigured were the Google Cloud CLI and its anthoscli add-on: `gcloud
version` segfaults (exit 139) with version 594.0.1, so both were purged (592 MB
freed). Nothing else uses them; the Python service account still worked in the
tests above.

Post-upgrade state:

* `dpkg --audit` empty, `apt-get -f install` → 0 to do, `apt-get upgrade` → 0.
* PipeWire is now **1.2.7** (was 0.3.65), WirePlumber 0.4.13.
* The Pi jack’s node was renamed by the kernel upgrade:
  `alsa_output.platform-3f00b840.mailbox.stereo-fallback` (was
  `alsa_output.platform-bcm2835_audio.stereo-fallback`). That is why the saved
  default sink no longer matched after reboot and the USB sink (priority 1009)
  took over again.
* Fixed robustly with
  `~/.config/wireplumber/main.lua.d/51-usb-sink-low-priority.lua`
  (source: `tools/51-usb-sink-low-priority.lua`): the unused USB playback sink
  gets `priority.session = 100`, so the Pi jack (1000) is always the default.
  Verified after `systemctl --user restart wireplumber`.
* The upgrade installed the real `pulseaudio` package and enabled its **user**
  service/socket. They were masked (`systemctl --user mask pulseaudio.service
  pulseaudio.socket`); PipeWire’s PulseAudio server remains the one in use
  (`pactl info` → “PulseAudio (on PipeWire 1.2.7)”).
* `apt-get autoremove` removed leftover QML/v4l2 packages; `apt-get clean`
  cleared the 1.1 GB archive cache. Disk: 6.5 GB used, 20 GB free.
* Re-checked after reboot: `pinctrl` still shows GPIO17 output/low and GPIO27
  input/high; `hw_check.py pins` works; `pw-play`/`ffmpeg` work.

Lesson for next time: disable that 04:00 reboot cron before a long upgrade, or
run the upgrade in a maintenance window.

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

### ALSA default routing fixed

`/etc/asound.conf` forced both playback and capture to card 1. Playback was
fine (card 1 is the speaker), but capture pointed at a card with no capture
stream, which is exactly the 2024 `capture slave is not defined` error. The old
`aiy.voice.audio` helper calls `arecord -D default`, so the legacy app could
never reach the USB microphone.

The file was backed up to `/etc/asound.conf.2024.bak` and removed. ALSA’s
default now goes through the PulseAudio-compatible PipeWire plugin. Verified:

```bash
arecord -D default -c 1 -r 48000 -f S16_LE -d 3 /tmp/defcap.wav   # records
aplay -D default /tmp/tone440.wav                                # exit 0
paplay /tmp/tone440.wav                                          # exit 0
aplay -L | head -4   # default: Playback/recording through the PulseAudio sound server
```

This makes `mpg123`, `aplay` and `arecord` (and the legacy `aiy` code) follow
the PipeWire default devices: speaker = Pi jack, microphone = USB adapter.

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
## 2026-12-03 — ReSpeaker 2-Mics Pi HAT V2.0 audio bring-up

* Fitted the new official **5.1 V/2.5 A** supply; `vcgencmd get_throttled` is
  `0x0`, 45–46 °C after playback. The old USB audio adapter is out of the path.
* The HAT was first connected through a ribbon cable. The TLV320AIC3104 never
  ACKed on I2C (no device at 0x18 after unbinding the driver), capture failed,
  and the kernel logged `-121` NAKs. **Mounting the HAT directly on the 40-pin
  header fixed it immediately.** Do not use that ribbon.
* Installed the Seeed `respeaker-2mic-v2_0-overlay`; extended it locally
  (`tools/respeaker-2mic-v2_0-overlay.dts`) with the codec supplies omitted
  upstream: AVDD/IOVDD/DRVDD = 3.3 V, DVDD = 1.8 V. `AUD_RST` (GPIO26) is
  driven high by the HAT; leave it as an input (driving it caused contention).
* Card `seeed2micvoicec` appears; codec at 0x18; I2C1 and I2S pins are muxed.
  Capture works on 2 channels. A quiet-room take measured about −32 dB mean /
  −13 dB peak (previously −60…−70 dB).
* JST speaker works from the codec `LINE/LEFT_LOP` output. Calibrated to
  `PCM 127 / Line DAC 105 / Line 7 (unmuted)`; higher analog settings clipped,
  lower settings were barely audible. Stored with `alsactl store`; survived
  reboot. Capture PGA was raised from 16 to 22 dB (AGC off), bringing live
  speech peaks from about −13 to −6 dB.
* The first “very silent playback” report was a test-tool artefact: the built-in
  440 Hz tone was generated at only −21 dBFS, so `--volume 1` was still quiet.
  The tone now sits around −9 dBFS; the full-scale Dutch TTS is comfortable.
  `loop` playback adds +6 dB with a limiter.
* Acoustic loopback proof: played the Dutch TTS through the JST speaker while
  recording from the HAT mics; Google STT returned
  “Dit is een test van de kartonnen madame”.
* PipeWire defaults now point at the HAT sink **and** source; `pw-play` and
  `arecord -D default` both work and survived a reboot.
* Arcade button and LED are disconnected because the HAT covers the header.
  The HAT’s own button is GPIO17 (idle high); there is no GPIO LED. `hw_check.py`
  now defaults to the HAT devices/button and no LED, with env overrides.
* The kernel still logs a transient `bcm2835-i2s ... I2S SYNC error!` at stream
  start; audio works. Watch for glitches.
* Next: confirm the HAT button, decide how to restore a console button/LED,
  then implement M3 (Groq Whisper STT, Google TTS, `/v1/turn`).
