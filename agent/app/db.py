"""SQLite persistence for the agent.

Game state is stored as JSON so new game types can be added without schema
changes; turns are kept for audit and scores are mirrored into a table for
future queries.
"""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any


SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS players (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS voice_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    player_id TEXT NOT NULL,
    embedding BLOB NOT NULL,
    model TEXT NOT NULL,
    threshold REAL NOT NULL DEFAULT 0.70,
    consent INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (player_id) REFERENCES players(id)
);

CREATE TABLE IF NOT EXISTS games (
    id TEXT PRIMARY KEY,
    game_type TEXT NOT NULL,
    rules_version TEXT NOT NULL,
    status TEXT NOT NULL,
    state_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id TEXT NOT NULL,
    turn_number INTEGER NOT NULL,
    player_id TEXT NOT NULL,
    action_json TEXT NOT NULL,
    accepted INTEGER NOT NULL,
    reason TEXT,
    score_delta INTEGER NOT NULL DEFAULT 0,
    narration TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (game_id) REFERENCES games(id)
);

CREATE TABLE IF NOT EXISTS scores (
    game_id TEXT NOT NULL,
    player_id TEXT NOT NULL,
    score INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (game_id, player_id),
    FOREIGN KEY (game_id) REFERENCES games(id)
);

CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    player_id TEXT,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    source TEXT,
    confidence REAL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id TEXT,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rules_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    game_type TEXT NOT NULL,
    version TEXT NOT NULL,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (game_type, version)
);

CREATE TABLE IF NOT EXISTS assistant_sessions (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    ended_at TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    title TEXT,
    summary TEXT
);

CREATE TABLE IF NOT EXISTS assistant_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (session_id) REFERENCES assistant_sessions(id)
);

CREATE TABLE IF NOT EXISTS tts_cache (
    hash TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    voice TEXT NOT NULL,
    audio_path TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str):
        self.path = path

    def connect(self) -> sqlite3.Connection:
        parent = os.path.dirname(os.path.abspath(self.path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def init(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA)
            # Additive migration for databases created before session lifecycle.
            columns = {
                row["name"]
                for row in conn.execute(
                    "PRAGMA table_info(assistant_sessions)"
                ).fetchall()
            }
            for name, definition in (
                ("ended_at", "TEXT"),
                ("status", "TEXT NOT NULL DEFAULT 'active'"),
                ("title", "TEXT"),
                ("summary", "TEXT"),
            ):
                if name not in columns:
                    conn.execute(
                        f"ALTER TABLE assistant_sessions ADD COLUMN {name} {definition}"
                    )


class GameRepository:
    def __init__(self, db: Database):
        self.db = db

    def ensure_player(self, player_id: str, name: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO players (id, name, created_at) "
                "VALUES (?, ?, ?)",
                (player_id, name, utcnow()),
            )

    def create_game(
        self,
        game_id: str,
        game_type: str,
        rules_version: str,
        state: dict[str, Any],
    ) -> None:
        now = utcnow()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO games "
                "(id, game_type, rules_version, status, state_json, "
                " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    game_id,
                    game_type,
                    rules_version,
                    state.get("status", "active"),
                    json.dumps(state, ensure_ascii=False),
                    now,
                    now,
                ),
            )

    def get_game(self, game_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM games WHERE id = ?", (game_id,)
            ).fetchone()
        if row is None:
            return None
        return {
            "id": row["id"],
            "game_type": row["game_type"],
            "rules_version": row["rules_version"],
            "status": row["status"],
            "state": json.loads(row["state_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def save_game(self, game_id: str, state: dict[str, Any]) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE games SET status = ?, state_json = ?, updated_at = ? "
                "WHERE id = ?",
                (
                    state.get("status", "active"),
                    json.dumps(state, ensure_ascii=False),
                    utcnow(),
                    game_id,
                ),
            )

    def record_turn(
        self,
        game_id: str,
        turn_number: int,
        player_id: str,
        action: dict[str, Any],
        accepted: bool,
        reason: str | None,
        score_delta: int,
        narration: str,
    ) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO turns "
                "(game_id, turn_number, player_id, action_json, accepted, "
                " reason, score_delta, narration, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    game_id,
                    turn_number,
                    player_id,
                    json.dumps(action, ensure_ascii=False),
                    int(accepted),
                    reason,
                    score_delta,
                    narration,
                    utcnow(),
                ),
            )

    def upsert_scores(self, game_id: str, players: list[dict[str, Any]]) -> None:
        with self.db.connect() as conn:
            for player in players:
                conn.execute(
                    "INSERT INTO scores (game_id, player_id, score) "
                    "VALUES (?, ?, ?) "
                    "ON CONFLICT(game_id, player_id) "
                    "DO UPDATE SET score = excluded.score",
                    (game_id, player["id"], int(player.get("score", 0))),
                )


class AssistantRepository:
    """Persistent conversation sessions and messages for the general agent."""

    def __init__(self, db: Database):
        self.db = db

    def create(self, player_id: str | None = None) -> str:
        import uuid

        session_id = uuid.uuid4().hex[:16]
        now = utcnow()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO assistant_sessions "
                "(id, created_at, updated_at, status) VALUES (?, ?, ?, 'active')",
                (session_id, now, now),
            )
        return session_id

    def get(self, session_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT id, created_at, updated_at, ended_at, status, title, summary "
                "FROM assistant_sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return None
            result = dict(row)
            result["message_count"] = int(
                conn.execute(
                    "SELECT COUNT(*) FROM assistant_messages WHERE session_id = ?",
                    (session_id,),
                ).fetchone()[0]
            )
        return result

    def get_or_create(self, session_id: str | None = None) -> str:
        if not session_id:
            return self.create()
        now = utcnow()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO assistant_sessions "
                "(id, created_at, updated_at, status) VALUES (?, ?, ?, 'active')",
                (session_id, now, now),
            )
            conn.execute(
                "UPDATE assistant_sessions SET updated_at = ? WHERE id = ?",
                (now, session_id),
            )
        return session_id

    def history(
        self, session_id: str, limit: int = 8
    ) -> list[dict[str, str]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT role, text FROM assistant_messages "
                "WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                (session_id, max(1, limit)),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def messages(
        self, session_id: str, limit: int = 200
    ) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT role, text, created_at FROM assistant_messages "
                "WHERE session_id = ? ORDER BY id ASC LIMIT ?",
                (session_id, max(1, min(limit, 1000))),
            ).fetchall()
        return [dict(row) for row in rows]

    def list(
        self,
        *,
        limit: int = 20,
        status: str | None = None,
        query: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("s.status = ?")
            params.append(status)
        if query:
            like = f"%{query.strip()}%"
            clauses.append(
                "(s.title LIKE ? OR s.summary LIKE ? OR EXISTS ("
                "SELECT 1 FROM assistant_messages m "
                "WHERE m.session_id = s.id AND m.text LIKE ?))"
            )
            params.extend([like, like, like])
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(max(1, min(limit, 100)))
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT s.id, s.created_at, s.updated_at, s.ended_at, "
                "s.status, s.title, s.summary, "
                "(SELECT COUNT(*) FROM assistant_messages m "
                " WHERE m.session_id = s.id) AS message_count "
                "FROM assistant_sessions s" + where +
                " ORDER BY s.updated_at DESC, s.id DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        return [dict(row) for row in rows]

    def end(
        self, session_id: str, reason: str | None = None
    ) -> dict[str, Any] | None:
        current = self.get(session_id)
        if current is None:
            return None
        if current["status"] == "active":
            now = utcnow()
            title = current.get("title")
            summary = current.get("summary")
            with self.db.connect() as conn:
                first = conn.execute(
                    "SELECT text FROM assistant_messages "
                    "WHERE session_id = ? AND role = 'user' "
                    "ORDER BY id ASC LIMIT 1",
                    (session_id,),
                ).fetchone()
                last = conn.execute(
                    "SELECT text FROM assistant_messages "
                    "WHERE session_id = ? AND role = 'assistant' "
                    "ORDER BY id DESC LIMIT 1",
                    (session_id,),
                ).fetchone()
                if first:
                    title = title or str(first["text"]).strip()[:100]
                if first or last:
                    parts = []
                    if first:
                        parts.append(
                            "Eerste vraag: "
                            + str(first["text"]).strip()[:200]
                        )
                    if last:
                        parts.append(
                            "Laatste antwoord: "
                            + str(last["text"]).strip()[:250]
                        )
                    summary = summary or " | ".join(parts)[:500]
                conn.execute(
                    "UPDATE assistant_sessions SET status = 'ended', "
                    "ended_at = ?, updated_at = ?, title = ?, summary = ? "
                    "WHERE id = ? AND status = 'active'",
                    (now, now, title, summary, session_id),
                )
        return self.get(session_id)

    def is_ended(self, session_id: str) -> bool:
        current = self.get(session_id)
        return current is not None and current["status"] != "active"

    def finalize_metadata(self, session_id: str) -> None:
        """Fill title/summary once the final assistant message is stored."""
        with self.db.connect() as conn:
            current = conn.execute(
                "SELECT title, summary FROM assistant_sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if current is None:
                return
            first = conn.execute(
                "SELECT text FROM assistant_messages "
                "WHERE session_id = ? AND role = 'user' ORDER BY id ASC LIMIT 1",
                (session_id,),
            ).fetchone()
            last = conn.execute(
                "SELECT text FROM assistant_messages "
                "WHERE session_id = ? AND role = 'assistant' ORDER BY id DESC LIMIT 1",
                (session_id,),
            ).fetchone()
            title = (
                str(first["text"]).strip()[:100] if first else current["title"]
            )
            parts = []
            if first:
                parts.append(
                    "Eerste vraag: " + str(first["text"]).strip()[:200]
                )
            if last:
                parts.append(
                    "Laatste antwoord: " + str(last["text"]).strip()[:250]
                )
            summary = " | ".join(parts)[:500] if parts else current["summary"]
            conn.execute(
                "UPDATE assistant_sessions SET title = ?, summary = ? WHERE id = ?",
                (title, summary, session_id),
            )

    def abandon_stale(self, max_idle_minutes: int = 30) -> list[str]:
        """Mark sessions whose client vanished; return their IDs for cleanup."""
        from datetime import timedelta

        cutoff = (
            datetime.now(timezone.utc)
            - timedelta(minutes=max(1, max_idle_minutes))
        ).isoformat(timespec="seconds")
        now = utcnow()
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id FROM assistant_sessions "
                "WHERE status = 'active' AND updated_at < ?",
                (cutoff,),
            ).fetchall()
            session_ids = [str(row["id"]) for row in rows]
            conn.execute(
                "UPDATE assistant_sessions SET status = 'abandoned', "
                "ended_at = ?, updated_at = ? "
                "WHERE status = 'active' AND updated_at < ?",
                (now, now, cutoff),
            )
        return session_ids

    def append(self, session_id: str, role: str, text: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO assistant_messages "
                "(session_id, role, text, created_at) VALUES (?, ?, ?, ?)",
                (session_id, role, text, utcnow()),
            )
            conn.execute(
                "UPDATE assistant_sessions SET updated_at = ? WHERE id = ?",
                (utcnow(), session_id),
            )


class TTSCacheRepository:
    """Lookup and insert rows in the ``tts_cache`` table."""

    def __init__(self, db: Database):
        self.db = db

    def get(self, key: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT hash, text, voice, audio_path, created_at "
                "FROM tts_cache WHERE hash = ?",
                (key,),
            ).fetchone()
        return dict(row) if row is not None else None

    def put(
        self, key: str, text: str, voice: str, audio_path: str
    ) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO tts_cache "
                "(hash, text, voice, audio_path, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (key, text, voice, audio_path, utcnow()),
            )


class VoiceProfileRepository:
    """Voice embeddings and consent metadata; raw audio is never stored."""

    def __init__(self, db: Database):
        self.db = db

    def ensure_player(self, player_id: str, name: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO players (id, name, created_at) "
                "VALUES (?, ?, ?)",
                (player_id, name, utcnow()),
            )

    def replace_profile(
        self,
        player_id: str,
        embedding: bytes,
        model: str,
        threshold: float,
        consent: int,
    ) -> int:
        now = utcnow()
        with self.db.connect() as conn:
            conn.execute(
                "DELETE FROM voice_profiles WHERE player_id = ?",
                (player_id,),
            )
            cursor = conn.execute(
                "INSERT INTO voice_profiles "
                "(player_id, embedding, model, threshold, consent, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (player_id, embedding, model, threshold, int(consent), now),
            )
            return int(cursor.lastrowid)

    def list_profiles(
        self, consented_only: bool = False, with_embeddings: bool = False
    ) -> list[dict[str, Any]]:
        columns = (
            "vp.id, vp.player_id, p.name, vp.model, vp.threshold, "
            "vp.consent, vp.created_at"
        )
        if with_embeddings:
            columns += ", vp.embedding"
        query = (
            f"SELECT {columns} FROM voice_profiles vp "
            "JOIN players p ON p.id = vp.player_id "
        )
        params: tuple[Any, ...] = ()
        if consented_only:
            query += "WHERE vp.consent = 1 "
        query += "ORDER BY vp.created_at ASC, vp.id ASC"
        with self.db.connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    def delete_for_player(self, player_id: str) -> int:
        with self.db.connect() as conn:
            cursor = conn.execute(
                "DELETE FROM voice_profiles WHERE player_id = ?",
                (player_id,),
            )
            return int(cursor.rowcount)
