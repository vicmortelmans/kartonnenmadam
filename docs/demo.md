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
/home/vic/km/madam_client.py --new-session --text "help"
/home/vic/km/madam_client.py --text "Hoe laat is het?"
/home/vic/km/madam_client.py --text "Wat is een capibara?"
```

The third call should retain the same session as the second.

## 3. Voice conversation session

```bash
/home/vic/km/madam_client.py --new-session
```

Short-press the arcade button once to start a conversation. The client creates a
new server-owned session, then captures continuously, detects complete
utterances locally, and sends them to the assistant. The LED stays on while the
session is listening. TTS playback pauses capture so the HAT does not hear its
own speaker.

Ask naturally to stop (for example **“tot ziens”** or **“stop deze sessie”**).
The agent calls `session-manager__session_end`; the server archives the
transcript and returns a session-ended signal, and the client returns to
tap-to-start. The HTTP API lists and reads archived sessions with dates and
timestamps. A short press while the agent is not speaking deliberately does
nothing, so an accidental tap does not end the session. A press during playback
interrupts the reply.

While Cline is still running, new speech is sent through the existing steering
path so the active agent run incorporates it instead of starting a competing
turn.

Game mode has been retired as a separate client workflow: games are now normal
assistant requests handled by the agent and its skills.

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

Start a conversation session and ask a question. Press the arcade button while
the reply is playing to stop playback. A press while the agent is not speaking is
ignored, so it cannot accidentally end the session. Ask to stop to end the
session; the agent-driven end signal archives it.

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
