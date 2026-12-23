"""Persist LiveKit AgentSession reports as local transcript artifacts.

LiveKit Cloud observability is not available on a self-hosted media server.
`JobContext.make_session_report()` is self-hosted compatible and contains the
final chat history, events, identifiers and close reason. We store it outside
git as JSON plus a compact Markdown transcript for the workspace MCP server.
"""
from __future__ import annotations

import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LOG = logging.getLogger("madam-livekit-transcripts")
_SAFE_ID = re.compile(r"[^A-Za-z0-9_.-]+")


def _utc_iso(timestamp: float | None = None) -> str:
    if timestamp is None:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat(
        timespec="seconds"
    )


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)


def _message_text(item: dict[str, Any]) -> str:
    content = item.get("content")
    if isinstance(content, str):
        return content.strip()
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for part in content:
        if isinstance(part, str):
            parts.append(part)
        elif isinstance(part, dict):
            text = part.get("text") or part.get("transcript")
            if isinstance(text, str):
                parts.append(text)
    return " ".join(part.strip() for part in parts if part.strip()).strip()


def transcript_markdown(data: dict[str, Any]) -> str:
    """Create a compact, human/LLM-readable transcript from a report dict."""
    lines = [
        f"# Gesprek {data.get('session_id', '')}",
        "",
        f"- Ruimte: {data.get('room', '')}",
        f"- Job: {data.get('job_id', '')}",
        f"- Start: {_utc_iso(data.get('started_at'))}",
        f"- Einde: {_utc_iso(data.get('timestamp'))}",
        f"- Reden: {data.get('close_reason', '')}",
        f"- Beurten gebruiker: {data.get('user_turns', 0)}",
        "",
        "## Transcript",
        "",
    ]

    history = data.get("chat_history") or {}
    message_count = 0
    for item in history.get("items", []):
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        role = str(item.get("role") or "")
        text = _message_text(item)
        if not text:
            continue
        message_count += 1
        label = "Gebruiker" if role == "user" else "Madam" if role == "assistant" else role
        interrupted = " (onderbroken)" if item.get("interrupted") else ""
        lines.append(f"**{label}{interrupted}:** {text}")
        lines.append("")

    if message_count == 0:
        lines.append("[geen tekstberichten in dit gesprek]")
    return "\n".join(lines).rstrip() + "\n"


def write_session_report(
    report: dict[str, Any],
    root: Path,
    *,
    session_id: str | None = None,
) -> tuple[str, Path, Path]:
    """Write one report and its Markdown transcript; return id and paths."""
    session_id = _SAFE_ID.sub("-", session_id or uuid.uuid4().hex[:16]).strip("-")
    if not session_id:
        session_id = uuid.uuid4().hex[:16]

    data = dict(report)
    data["session_id"] = session_id
    data["saved_at"] = _utc_iso()
    if data.get("started_at") is None:
        data["started_at"] = data.get("timestamp")

    started = data.get("started_at")
    stamp = _utc_iso(started).replace(":", "").replace("-", "")
    stamp = stamp.replace("+0000", "Z")
    stem = f"{stamp}-{session_id}"
    json_path = root / f"{stem}.json"
    markdown_path = root / f"{stem}.md"

    _atomic_write(
        json_path,
        json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n",
    )
    _atomic_write(markdown_path, transcript_markdown(data))

    index_entry = {
        "session_id": session_id,
        "json": json_path.name,
        "markdown": markdown_path.name,
        "started_at": data.get("started_at"),
        "ended_at": data.get("timestamp"),
        "room": data.get("room"),
        "close_reason": data.get("close_reason"),
        "user_turns": data.get("user_turns", 0),
        "saved_at": data["saved_at"],
    }
    root.mkdir(parents=True, exist_ok=True)
    index_path = root / "index.jsonl"
    with index_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(index_entry, ensure_ascii=False) + "\n")
    os.chmod(index_path, 0o600)

    LOG.info("session transcript saved: %s", json_path)
    return session_id, json_path, markdown_path
