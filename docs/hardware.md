# Hardware: wiring, audio devices, measurements

## Current build (2026-12-03): ReSpeaker 2-Mics Pi HAT V2.0

The USB audio adapter and jack mic are **no longer in the audio path**. The Pi
now carries a ReSpeaker 2-Mics Pi HAT V2.0 directly on the 40-pin header, on
the new 5.1 V/2.5 A supply, with the AIY speaker on the HAT’s JST amplifier.

> **Do not use the old ribbon cable between the Pi and this HAT.** With the
> ribbon, the TLV320AIC3104 codec never ACKed on I2C (no device at 0x18 after
> unbinding the driver), capture failed, and the kernel logged `-121` I2C NAKs.
> Mounting the HAT **directly** on the header fixed it immediately. If a
> stand-off is needed, use a known-good 40-pin pass-through, not that ribbon.

```
AIY speaker ──JST──► ReSpeaker V2.0 HAT (TLV320AIC3104 + PAM8302-class amp)
                         │ 40-pin, direct
                         ▼
                    Raspberry Pi 3B
```

### Audio devices

| ALSA card | Name | Role | Notes |
|---|---|---|---|
| 0 | `vc4hdmi` | HDMI audio | unused |
| 1 | `bcm2835 Headphones` | Pi 3.5 mm jack | unused; can stay as a fallback |
| 2 | `seeed2micvoicec` | **HAT mics + JST speaker** | `simple-card`, TLV320AIC3104 at I2C 0x18, I2S |

The HAT codec is a **TLV320AIC3104** (V2.0). The old V1 board uses a WM8960 at
0x1a; do not apply this overlay to a V1 board.

### Overlay and codec supplies

`/boot/firmware/config.txt` has:

```text
dtoverlay=respeaker-2mic-v2_0-overlay
```

The upstream Seeed overlay is missing the codec supply links. The local,
tracked copy is `tools/respeaker-2mic-v2_0-overlay.dts` and adds:

* AVDD / IOVDD / DRVDD = 3.3 V (`vdd_3v3_reg`);
* DVDD = 1.8 V (fixed-regulator declaration only; the HAT has its own LDO);
* no `reset-gpios`: **AUD_RST (GPIO26) is held high by the HAT itself** and is
  left as an input. Driving it from the Pi is not needed and caused contention.

The overlay also enables `i2c1` and the I2S consumer. The codec answers at
`0x18`; I2C1 is on GPIO2/3, I2S on GPIO18–21. The codec is bit/frame master
with its 24.576 MHz clock.

### Mixer and speaker level

The JST amplifier is fed from the codec’s **LINE/LEFT_LOP** output, not the
headphone output. The comfortable, persisted settings are:

| Control | Value |
|---|---|
| `PCM` | 127 (0 dB; PipeWire may raise it from the stored value) |
| `Line DAC` | 105 (−6.5 dB) |
| `Line` | 7 (+7.0 dB), **unmuted** |
| `PGA` (capture) | 32 (16 dB), AGC off |

Stored with `sudo alsactl store`; they survived a reboot. Higher analog settings
(PCM 120 / Line DAC 118 / Line 9) clipped and distorted; much lower settings
were barely audible. Capture PGA is **32 (16 dB)**; 44 (22 dB) made the ambient
floor hot (mean −9 dB / peak −2.2 dB), while 16 dB gave mean −31 dB / peak
−19.5 dB in the same room. The JST connection is a provisional 2-wire
connection to the AIY speaker and is confirmed working.

**The “silent playback” false alarm:** `hw_check.py` used to generate its
440 Hz test tone at only **−21 dBFS**, so even `--volume 1` sounded quiet. The
tone is now generated at about **−9 dBFS**. The Dutch TTS was already
full-scale (−5.2 dBFS peak) and is comfortable at the settings above. `loop`
playback now adds +6 dB with a limiter so normal speech is audible.

### Capture and default routing

Capture works with both channels:

```bash
arecord -D plughw:CARD=seeed2micvoicec -c 2 -r 48000 -f S16_LE -d 3 /tmp/mic.wav
```

A normal spoken take in a quiet room measured about **−32 dB mean / −13 dB
peak** at the old 22 dB PGA. After lowering PGA to 16 dB, ambient measured
mean −31 dB / peak −19.5 dB, and normal speech peaked around −6 dB. An acoustic
loopback (play the known Dutch TTS while recording from the HAT mics)
transcribed through Google STT as:

```text
Dit is een test van de kartonnen madame
```

so the microphones really are capturing speech, not just noise.

PipeWire/WirePlumber defaults now point at the HAT on both sides:

```text
Default Sink:   alsa_output.platform-soc_sound.stereo-fallback
Default Source: alsa_input.platform-soc_sound.stereo-fallback
```

`pw-play FILE` and `arecord -D default …` both work. The `tools/51-usb-sink-low-priority.lua`
rule is now irrelevant to the audio path and can be removed later; the USB
adapter is not present. New code should still prefer explicit devices:

```bash
aplay  -D plughw:CARD=seeed2micvoicec FILE
arecord -D plughw:CARD=seeed2micvoicec -c 2 -r 48000 -f S16_LE …
```

### Button and LED

The arcade button is now wired to **GPIO27** (physical pin 13, active low) and
tested: 10 press/release transitions were observed.  The arcade LED is being
moved to **GPIO22** (physical pin 15); its client env is
`MADAM_BUTTON_PIN=27`, `MADAM_LED_PIN=22`.

**Do not use GPIO26 for the arcade LED.**  On the ReSpeaker V2.0 schematic,
GPIO26 is `AUD_RST` for the TLV320AIC3104 codec.  A LED/resistor to ground on
that pin pulls the codec reset line low and contends with the HAT’s reset
circuit.  After moving the LED to GPIO22, GPIO26 still read low on this board,
but capture and playback work; leave 26 alone and check audio after any change.

GPIO17 belongs to the HAT’s own user button.  It can be used as an input in
parallel with an arcade switch, but never as an LED output.  Avoid 26, 17, the
I2C pins 2/3, the I2S pins 18–21, and the SPI LED pins when choosing a LED pin.

`hw_check.py` still defaults to the HAT button; use:

```bash
KM_BUTTON_PIN=27 KM_LED_PIN=22 /home/vic/km/hw_check.py pins
KM_BUTTON_PIN=27 /home/vic/km/hw_check.py button --seconds 15
KM_LED_PIN=22 /home/vic/km/hw_check.py led --blinks 3
```

The M5 client also supports `MADAM_BUTTON_PIN`, `MADAM_LED_PIN`, and
`MADAM_LED_ACTIVE_LOW` in `/home/vic/km/madam.env`; it lights the LED while
recording and while playing the reply.

### Power

The new official 5.1 V/2.5 A supply reads `throttled=0x0`; the Pi sat at
45–46 °C after playback. The HAT is powered directly from the 40-pin. If the
HAT’s micro-USB power input is used as well, keep the grounds common and do not
parallel mismatched 5 V supplies.

### Known cosmetic issue

The kernel logs `bcm2835-i2s ... I2S SYNC error!` at the start of a stream. It
is transient; capture and playback both work, including the STT loopback. Keep
an eye on it if audio ever starts glitching.

## Historical USB audio setup (2026-11-30 / 2026-12-01)

The notes below describe the previous USB-adapter wiring and are kept for
reference. They are **not** the current configuration.


## GPIO map (historical, 2026-11-30)

| Function | BCM GPIO | Physical pin | Direction | Idle | Source |
|---|---|---|---|---|---|
| Button LED | 17 | 11 | output (PWM) | low = off | `aiychatgpt.py`, `util.py` |
| Button | 27 | 13 | input, pull-up | high = released | `aiychatgpt.py`, `util.py` |
| Ground | — | 9/14/… | — | — | common |

The **original AIY Voice Kit v1** used GPIO23 (button) and GPIO25 (LED) on its
Voice HAT. This device was rewired in 2024 to 17/27, matching the code in
`~/aiychatgpt`. Idle pin states on 2026-11-30 were exactly
`17: op … lo` and `27: ip … hi`, consistent with that. Still worth confirming
against the photo.

`RPi.GPIO` 0.7.1a4, `gpiozero` 2.0, `lgpio` and `pigpio` are installed
system-wide, so either API works. For new code prefer `gpiozero`/`lgpio`
(`RPi.GPIO` is unmaintained); keep the pins configurable.

## Audio devices (historical, USB adapter)

| ALSA card | Name | Role | Notes |
|---|---|---|---|
| 0 | `vc4hdmi` | HDMI audio | unused |
| 1 | `bcm2835 Headphones` | **speaker output** | 3.5 mm jack, “PCM” mixer |
| 2 | `Device` / USB Audio | **microphone input** (and unused output) | C-Media `0d8c:0014`, Unitek Y-247A |

The USB descriptor confirms what the card is: input terminal `0x0201`
(Microphone, 1 channel), output terminal `0x0301` (Speaker), playback stereo
S16_LE at 44.1/48 kHz, capture **mono** S16_LE at 44.1/48 kHz. So the hardware
path is a plain USB mono microphone input; nothing exotic like a headset
button or an S/PDIF input.

Mixer state found:

* card 1 `PCM Playback Switch` = on, `PCM Playback Volume` = −19.88 dB
  (range −102.39 … +4.00 dB). Not muted.
* card 2: `Mic Capture Switch` on, `Mic Capture Volume` 35/35 (+23 dB),
  `Auto Gain Control` on, `Speaker Playback` 14/37 (−23 dB, unused).

PipeWire + WirePlumber is the sound server (1.2.7 / 0.4.13 after the
2026-11-30 upgrade). Initially its **default sink was the USB adapter**, which
is wrong for this wiring. Setting `wpctl set-default` once was not enough: the
kernel upgrade renamed the Pi-jack node from
`alsa_output.platform-bcm2835_audio.stereo-fallback` to
`alsa_output.platform-3f00b840.mailbox.stereo-fallback`, so the saved default
no longer matched and the USB sink (priority 1009 > 1000) won again.

Fixed with `tools/51-usb-sink-low-priority.lua`, installed as
`~/.config/wireplumber/main.lua.d/51-usb-sink-low-priority.lua`: it gives the
unused USB playback sink `priority.session = 100`, so the Pi jack is always the
default, whatever the platform node name becomes. Verify with:

```bash
wpctl status                     # * marks the default sink
wpctl get-volume @DEFAULT_AUDIO_SINK@
systemctl --user restart wireplumber   # after editing the rule
```

`/etc/asound.conf` (from 2024) used to force the ALSA default to card 1:

```
defaults.pcm.card 1
defaults.ctl.card 1
```

That is right for playback (`mpg123`, `aplay`) but **wrong for capture**: the
default capture device pointed at a card with no capture stream, which is the
`capture slave is not defined` error from the 2024 log, and it is why the old
`aiy.voice.audio` code (`arecord -D default`) could never reach the USB mic.

That file was **removed on 2026-11-30** (backup: `/etc/asound.conf.2024.bak`).
ALSA’s default now goes through the PulseAudio-compatible PipeWire plugin:
playback to the default sink (Pi jack), capture from the default source (USB
mic). Verified:

```
arecord -D default …   → records, noise floor as expected
aplay -D default …     → exit 0
paplay …               → exit 0
aplay -L               → "default: Playback/recording through the PulseAudio sound server"
```

New code should still use explicit device names rather than relying on the
default:

* playback: `pw-play FILE` (default sink), `aplay -D default FILE`, or an
  explicit `plughw:CARD=Headphones`
* capture: `arecord -D plughw:CARD=Device -c 1 -r 48000 -f S16_LE`
  (or `pw-record`, which uses the default source)

## 2026-12-01 rewiring: USB adapter in and out (historical)

Vic moved both ends to the USB adapter (C-Media `0d8c:0014`):

```
microphone ──► USB adapter mic input
speaker (amplified) ◄── USB adapter output
```

The Pi’s 3.5 mm jack is no longer used. Card 2 “Speaker” was at 14/37
(−23 dB), which explains why everything sounded faint; it is now 32–37/37.
The Pi jack’s PCM was also raised from −19.9 dB to −6 dB.

**PipeWire 1.2.7 regression:** `pw-play` to this USB sink hangs forever (killed
by timeout), while `aplay -D plughw:CARD=Device` plays the same file and exits
0. `paplay`/`aplay -D default` are fine for the Pi jack. The test tool
therefore uses **ALSA direct** by default (`KM_BACKEND=alsa`), with
`KM_BACKEND=pipewire` as an opt-in. This also fixes the “loop hangs during
playback” symptom.

**Under-voltage:** `vcgencmd get_throttled` returned `0x50000` on 2026-12-01
(bit 16 = under-voltage occurred, bit 18 = throttling occurred). That can cause
USB dropouts and spontaneous reboots; use a 5 V/2.5 A supply and do not power
the GF1002 amplifier from the Pi’s 5 V rail.

**Microphone:** the converter’s ADC is alive. `hw_check.py cable-loop` played a
440 Hz tone through the adapter output while recording from its mic input and
captured it at −2.5 dB mean / 0.0 dB peak (440 Hz band max −9.4 dB) — with **no
cable fitted**, so this was acoustic or internal coupling. A normal `record`
while speaking still read −70 dB. The remaining question is whether the mic is
in the wrong jack (pink vs green), is a low-output/dynamic mic, or is not
biased correctly; the controlled unplug tests in the next-session list settle
it.

## Measurements on 2026-11-30

| Test | Result | Reading |
|---|---|---|
| Capture, 8 s, PipeWire source, AGC on | mean −73.4 dB, max −60.8 dB | noise floor only |
| Capture, 5 s, direct `plughw:CARD=Device`, AGC on | mean −74.0 dB, max −60.2 dB | same |
| Capture stereo, per channel | max −61.1 dB both | no hidden live channel |
| Acoustic loopback: play 440 Hz 5 s @ sink 0.25 + PCM −19.9 dB while recording | 440 Hz band mean −91 dB, max −81 dB | tone not picked up |
| 50 Hz band during the same take | mean −80 dB, max −73 dB | ordinary low-level noise |
| Playback of 440 Hz to card 1 | `pw-play` exits 0, no ALSA error | software path OK, audibility unknown |

Interpretation: no microphone signal was observed. Be careful, though: the
recordings were made at night in a silent room, and a healthy low-gain mic in
a silent room can legitimately peak around −60 dB. The acoustic loopback is
only conclusive if the speaker was actually audible (the analog pot may have
been at zero). Hence the spoken test and the cable loopback in the procedure
below; only those separate “quiet room” from “dead input”.

A 2024 recording made through the same USB adapter (`/home/vic/test.wav`)
is also at noise-floor level (−73 dB mean, −45 dB peak), while
`~/aiychatgpt/aiy/test.wav` contains loud audio (−6.5 dB peak, but not
recognised as speech). That is weak evidence that the microphone path has not
worked since the adapter was fitted.

## Test procedure for the next physical session

1. `hw_check.py pins` → expect `LED 0`, `BUTTON 1`. Press the button: `BUTTON`
   must go to `0`; if it does not, the pin map is wrong.
2. `hw_check.py led --blinks 5` → the button light blinks. If it does not,
   check the LED polarity/resistor and the 4-wire connector.
3. `hw_check.py button --seconds 15` → press/release lines appear.
4. Set the analog pot to the middle. `hw_check.py play --volume 0.3` → tone
   audible? Does the hiss get louder/softer with the pot? A hiss that does not
   change with the pot points at amp self-noise or a ground loop.
5. `hw_check.py record --seconds 5` while speaking normally at ~30 cm. A
   healthy cheap mic in a quiet room peaks around −35…−20 dB. Still ≈ −60 dB?
   Isolate the fault:
   * try a known-good mic/headset (e.g. phone earbuds with a mic) on the
     adapter — works? then the jack mic or its plug is the problem;
   * try the jack mic on a phone/PC — works there? then the adapter or its
     bias is the problem;
   * try TRS vs TRRS: some adapters expect the mic on a different ring;
   * **cable loopback**: with a 3.5 mm male-male cable, connect the adapter’s
     output to its own mic input, play a quiet tone to sink 32 and record —
     if the tone appears, the ADC and adapter are fine and the microphone (or
     its plug/bias) is the fault. No ears needed for this one.
5b. Speaker isolation while the tone plays: turn the pot to zero (hiss gone?
   then it is upstream), unplug the Pi jack from the amp (hiss remains? then
   it is amp self-noise/power), and try the USB adapter’s output as the source.
6. The combined test is `hw_check.py loop`: hold the button (LED on), speak,
   release (LED off), and the take is played back on the speaker. This
   exercises button + LED + mic + speaker in one go, which is exactly the
   baseline the assistant needs.
6. If the tone is inaudible on the Pi jack, try the USB adapter’s output as a
   temporary speaker source (`wpctl set-default 32`) to prove the amp/speaker.
7. **Compare the two outputs.** The Pi 3’s PWM headphone jack is noisy by
   design; the USB adapter has a real DAC and its “Speaker” output is currently
   unused. If the amp input can be moved to the adapter’s green jack, that may
   remove most of the hiss and make the whole chain one USB device:
   `wpctl set-default 32`, raise card 2 “Speaker” volume, replay the tone.
   Keep whichever output is cleaner; both are documented here.

## Open questions

* What exactly are the 2 wires to the volume PCB? (amp power vs PWM control)
* Is the speaker plugged into the Pi jack or into the USB adapter’s output?
* TRS or TRRS microphone? Does the adapter supply plug-in power?
* Was the hiss present with the Pi powered but the jack unplugged? (isolates
  amp self-noise from Pi output noise)
