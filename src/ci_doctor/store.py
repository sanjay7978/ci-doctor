"""SQLite run log, which feeds the dashboard and the resume metrics."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT, repo TEXT, sha TEXT, run_id INTEGER,
  failure_type TEXT, reproduced INTEGER, attempts INTEGER, fixed INTEGER,
  cheat_rejections INTEGER, model TEXT, prompt_tokens INTEGER, completion_tokens INTEGER,
  seconds REAL, pr_url TEXT, notes TEXT
)"""


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute(SCHEMA)
    return conn


def record_run(conn: sqlite3.Connection, **fields) -> None:
    fields.setdefault("created_at", datetime.now(UTC).isoformat())
    cols = ", ".join(fields)
    marks = ", ".join("?" for _ in fields)
    conn.execute(f"INSERT INTO runs ({cols}) VALUES ({marks})", list(fields.values()))
    conn.commit()
