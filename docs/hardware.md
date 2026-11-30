# Hardware: wiring, audio devices, measurements

## The device as it stands

The original AIY Voice HAT is **not** in the Pi any more (no ALC5645 card shows
up, and there is no Google USB device). What remains is the cardboard box, the
console button, a speaker with a volume control, and a GPIO breakout board.
The microphone is a jack mic on a cheap USB audio converter.

```
          USB                        3.5 mm jack
 jack mic ───► C-Media adapter ───► Pi 3B ───► volume control/amp ───► speaker
                (card 2)             (card 1)
```

```
 console button ──4 wires──► GPIO breakout ──► 40-pin header
 volume control ──2 wires──► GPIO breakout ──► 40-pin header   (purpose TBD)
```

The 4 button wires are almost certainly LED +, LED −, button contact, ground:
the LED is driven directly from a GPIO in the old code. The 2 wires to the
volume PCB are most likely 5 V and ground for a small amplifier board; if so,
they are not software-controlled and the pot is analog. **Please confirm with a
photo** — if those 2 wires are actually a GPIO/PWM control line, the volume is
controllable and the plan changes.

## GPIO map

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

## Audio devices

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

PipeWire 0.3.65 + WirePlumber is the sound server. Initially its **default
sink was the USB adapter**, which is wrong for this wiring; it is now set to
the Pi jack:

```bash
wpctl set-default 68     # 68 = alsa_output.platform-bcm2835_audio.stereo-fallback
wpctl status
```

WirePlumber stores that in `~/.local/state/wireplumber/`, so it survives a
reboot.

`/etc/asound.conf` (from 2024) still says:

```
defaults.pcm.card 1
defaults.ctl.card 1
```

That is right for playback (`mpg123`, `aplay`) but wrong for capture: the
default capture device then points at a card with no capture stream. The 2024
log even mentions `capture slave is not defined`. For new code use explicit
device names rather than fudging this file:

* playback: `pw-play --target alsa_output.platform-bcm2835_audio.stereo-fallback FILE`
  or ALSA `plughw:CARD=Headphones`
* capture:  `arecord -D plughw:CARD=Device -c 1 -r 48000 -f S16_LE`
  or PipeWire’s default source (already the USB mic)

If legacy tools must keep working, replace the two defaults with an `asym`
default (playback → card 1, capture → card 2). Not done yet, because it forces
apps to bypass PipeWire.

## Measurements on 2026-11-30

| Test | Result | Reading |
|---|---|---|
| Capture, 8 s, PipeWire source, AGC on | mean −73.4 dB, max −60.8 dB | noise floor only |
| Capture, 5 s, direct `plughw:CARD=Device`, AGC on | mean −74.0 dB, max −60.2 dB | same |
| Capture stereo, per channel | max −61.1 dB both | no hidden live channel |
| Acoustic loopback: play 440 Hz 5 s @ sink 0.25 + PCM −19.9 dB while recording | 440 Hz band mean −91 dB, max −81 dB | tone not picked up |
| 50 Hz band during the same take | mean −80 dB, max −73 dB | ordinary low-level noise |
| Playback of 440 Hz to card 1 | `pw-play` exits 0, no ALSA error | software path OK, audibility unknown |

Interpretation: the ADC is alive (it produces dither/noise) but sees no
signal. Either the microphone does not reach it, or the speaker produced no
sound at that moment. The hiss Vic hears proves the amplifier is powered; it
does not prove the Pi jack is reaching it.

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
