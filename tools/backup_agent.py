#!/usr/bin/env python3
"""Create a consistent SQLite backup of agent/data/madam.db and prune old ones.

Run from cron (daily, after the 04:00 reboot) or manually:
  python3 tools/backup_agent.py
"""
from __future__ import annotations

import argparse
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DB_PATH = REPO / "agent" / "data" / "madam.db"
BACKUP_DIR = REPO / "agent" / "data" / "backups"
KEEP_DAYS = 30


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=str(DB_PATH))
    parser.add_argument("--dir", default=str(BACKUP_DIR))
    parser.add_argument("--keep-days", type=int, default=KEEP_DAYS)
    args = parser.parse_args()
    db_path = Path(args.db)
    backup_dir = Path(args.dir)
    if not db_path.is_file():
        print(f"database not found: {db_path}")
        return 1
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    target = backup_dir / f"madam-{stamp}.db"
    with sqlite3.connect(db_path) as source:
        with sqlite3.connect(target) as destination:
            source.backup(destination)
    with sqlite3.connect(target) as check:
        result = check.execute("PRAGMA integrity_check").fetchone()[0]
    if result != "ok":
        print(f"integrity check failed: {result}")
        return 1
    cutoff = time.time() - max(1, args.keep_days) * 86400
    for old in backup_dir.glob("madam-*.db"):
        if old != target and old.stat().st_mtime < cutoff:
            old.unlink()
    print(f"{target} ({target.stat().st_size} bytes, integrity ok)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
