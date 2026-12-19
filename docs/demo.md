# Kartonnen Madam demo

Assumes the agent is live on `vicstp` and the Pi is booted with the ReSpeaker HAT
and arcade button/LED.

## 1. Health check

```bash
ssh vic@google.local
curl -s http://192.168.68.131:8787/v1/health
```

Expect `version: 0.4.0`, `stt_provider: google`, `tts_enabled: true`.

## 2. Text assistant

On the Pi:

```bash
/home/vic/km/madam_client.py --mode assistant --new-session --text "help"
/home/vic/km/madam_client.py --mode assistant --text "Hoe laat is het?"
/home/vic/km/madam_client.py --mode assistant --text "Wat is een capibara?"
```

The third call should retain the same session as the second.

## 3. Voice assistant

```bash
/home/vic/km/madam_client.py --mode assistant --new-session
```

Hold the arcade button, ask a question, release. The LED is on while
recording/playing; the reply is spoken through the HAT speaker.

While the agent is still thinking, hold the button again, say a steering
instruction, and release. That clip is sent to the active Cline request; the
final answer incorporates it. This is the voice equivalent of typing more
input into a running Cline task.

Good demo questions:

* “Hoe laat is het?”
* “Wat is een capibara?”
* “Wat is er recent nieuw over Arduino?”
* “Zoek op wanneer de volgende Belgische feestdag is.”
* “Wat kun je doen?”
* “Herhaal dat.”

Web questions use the local SearXNG service and return short answers with
source names. Press the button during the reply to interrupt it.

## 4. Word game

```bash
/home/vic/km/madam_client.py --new-game --players Vic
```

Hold, say a word, release. The deterministic game still owns legality and
scores.

## 4. Teach a skill

The first version supports declarative text skills. They are saved in
`/workspace/skills`; a draft is not active until explicitly activated.

```text
“Welke vaardigheden heb je?”
“Leer een nieuwe vaardigheid: maak een ochtendbriefing met tijd, datum en een korte groet.”
“Activeer skill ochtendbriefing.”
“Doe de ochtendbriefing.”
```

The agent writes `skill.json` and `SKILL.md` under `drafts/`, then moves the
skill to `active/` after activation. It does not execute Python code. See
`docs/skills.md` for the workspace, audit log and boundaries.

## 5. Barge-in

Start a longer spoken reply, then press the arcade button while it is playing.
Playback should stop immediately and the client should begin a new recording
turn. The LED goes from speaking to listening.

## 6. Timing

The client prints:

```text
timings (ms): stt=..., agent=..., tts=...
```

The server sends `X-Madam-STT-Ms`, `X-Madam-Agent-Ms`, and `X-Madam-TTS-Ms`.
This is the baseline for later streaming work.

## Current scope

The assistant does **not** yet execute side-effecting tools such as timers,
home control, or calendar changes. It supports time/date/help/repeat/stop and
general Dutch questions. The game and assistant sessions are stored in SQLite;
raw audio is not stored by the agent.
