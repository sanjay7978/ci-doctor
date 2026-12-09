"""SQLite run log, which feeds the dashboard and the resume metrics."""

from __future__ import annotations

import sqlite3
import statistics
from datetime import UTC, datetime
from pathlib import Path

OUTCOMES = ("fixed", "not_fixed", "skipped", "not_reproduced", "error")
_ATTEMPTED = ("fixed", "not_fixed")

# column name -> SQL type; the single source of truth for create and migrate.
COLUMNS = {
    "created_at": "TEXT",
    "repo": "TEXT",
    "sha": "TEXT",
    "run_id": "INTEGER",
    "failure_type": "TEXT",
    "reproduced": "INTEGER",
    "attempts": "INTEGER",
    "fixed": "INTEGER",
    "cheat_rejections": "INTEGER",
    "model": "TEXT",
    "prompt_tokens": "INTEGER",
    "completion_tokens": "INTEGER",
    "seconds": "REAL",
    "pr_url": "TEXT",
    "notes": "TEXT",
    "provider": "TEXT",
    "outcome": "TEXT",
    "run_url": "TEXT",
    "comment_url": "TEXT",
}

SCHEMA = (
    "CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    + ", ".join(f"{name} {typ}" for name, typ in COLUMNS.items())
    + ")"
)


def connect(path: str) -> sqlite3.Connection:
    if path != ":memory:":
        Path(path).expanduser().parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute(SCHEMA)
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(runs)")}
    for name, typ in COLUMNS.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE runs ADD COLUMN {name} {typ}")
    conn.commit()
    return conn


def record_run(conn: sqlite3.Connection, **fields) -> int:
    unknown = set(fields) - set(COLUMNS)
    if unknown:
        raise ValueError(f"unknown column(s): {', '.join(sorted(unknown))}")
    if fields.get("outcome") is not None and fields["outcome"] not in OUTCOMES:
        raise ValueError(f"outcome must be one of {OUTCOMES}, got {fields['outcome']!r}")
    fields.setdefault("created_at", datetime.now(UTC).isoformat())
    values = [int(v) if isinstance(v, bool) else v for v in fields.values()]
    cols = ", ".join(fields)
    marks = ", ".join("?" for _ in fields)
    cur = conn.execute(f"INSERT INTO runs ({cols}) VALUES ({marks})", values)
    conn.commit()
    return cur.lastrowid


def recent_runs(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    rows = conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,))
    return [dict(r) for r in rows]


def _tally(rows: list[sqlite3.Row], key: str) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for r in rows:
        bucket = out.setdefault(r[key] or "unknown", {"runs": 0, "fixed": 0})
        bucket["runs"] += 1
        bucket["fixed"] += 1 if r["outcome"] == "fixed" else 0
    return out


def summary(conn: sqlite3.Connection) -> dict:
    rows = conn.execute("SELECT * FROM runs").fetchall()
    attempted = [r for r in rows if r["outcome"] in _ATTEMPTED]
    fixed = [r for r in attempted if r["outcome"] == "fixed"]
    cheats = [r for r in attempted if (r["cheat_rejections"] or 0) > 0]
    n = len(attempted)
    by_outcome: dict[str, int] = {}
    for r in rows:
        key = r["outcome"] or "unknown"
        by_outcome[key] = by_outcome.get(key, 0) + 1
    seconds = [r["seconds"] for r in attempted if r["seconds"] is not None]
    attempts = [r["attempts"] for r in fixed if r["attempts"] is not None]
    return {
        "runs": len(rows),
        "attempted": n,
        "fixed": len(fixed),
        "fix_rate": round(len(fixed) / n, 3) if n else 0.0,
        "cheat_runs": len(cheats),
        "cheat_rate": round(len(cheats) / n, 3) if n else 0.0,
        "avg_attempts_fixed": round(statistics.mean(attempts), 3) if attempts else 0.0,
        "median_seconds": round(statistics.median(seconds), 3) if seconds else 0.0,
        "prompt_tokens": sum(r["prompt_tokens"] or 0 for r in rows),
        "completion_tokens": sum(r["completion_tokens"] or 0 for r in rows),
        "by_type": _tally(attempted, "failure_type"),
        "by_model": _tally(attempted, "model"),
        "by_outcome": by_outcome,
    }
