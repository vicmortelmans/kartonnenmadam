# Project memory — Kartonnen Madam

This directory is the compact orientation layer for future Cline sessions. The
source of truth remains the code, tests and user-facing documentation under
`docs/` and `agent/`.

## Documents

| File | Use it when you need |
|---|---|
| [`architecture.md`](architecture.md) | The current components, request paths, session lifecycle and deployment shape. |
| [`decisions.md`](decisions.md) | Why the current design was chosen, and which earlier approaches are superseded. |
| [`solutions.md`](solutions.md) | Verified fixes for concrete problems (MCP config, Cline shutdown, STT channels, VAD, TTS). |
| [`current-state.md`](current-state.md) | What is implemented, tested, deployed and still open as of 2026-12-21. |

## Project in one paragraph

Kartonnen Madam is a Raspberry Pi + ReSpeaker voice terminal talking to a
FastAPI agent on the LAN. The agent keeps SQLite state, runs Google STT/TTS and
routes free-form conversation through a Node Cline SDK sidecar. A short button
press starts a **server-owned voice session**. The Pi segments speech locally,
the server keeps the transcript, and the agent ends the session through a
`session-manager` MCP tool when the user asks to stop. Sessions are archived, not
deleted.

## Session reports

Literal session transcripts live in the repository root as
`VERSLAG-<date>-<context>.md`. They are historical records, not project rules.
The complete current report is
[`VERSLAG-2026-11-30-kartonnen-madam.md`](../../VERSLAG-2026-11-30-kartonnen-madam.md),
generated from the full Cline VS Code session log. The earlier
[`VERSLAG-2026-12-21-spraaksessie-levenscyclus.md`](../../VERSLAG-2026-12-21-spraaksessie-levenscyclus.md)
is a later partial report and points to the complete one.

## Rules

Read [`../rules/project-memory.md`](../rules/project-memory.md) before changing
sessions, credentials, runtime data or deployment configuration.
