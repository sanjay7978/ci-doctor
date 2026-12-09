import sqlite3

import pytest

from ci_doctor import store

OLD_SCHEMA = """CREATE TABLE runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT, repo TEXT, sha TEXT, run_id INTEGER,
  failure_type TEXT, reproduced INTEGER, attempts INTEGER, fixed INTEGER,
  cheat_rejections INTEGER, model TEXT, prompt_tokens INTEGER, completion_tokens INTEGER,
  seconds REAL, pr_url TEXT, notes TEXT)"""


def test_migrates_old_schema(tmp_path):
    path = tmp_path / "sub" / "old.db"
    path.parent.mkdir()
    raw = sqlite3.connect(path)
    raw.execute(OLD_SCHEMA)
    raw.execute("INSERT INTO runs (repo, attempts) VALUES ('a/b', 2)")
    raw.commit()
    raw.close()
    conn = store.connect(str(path))
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(runs)")}
    assert {"provider", "outcome", "run_url", "comment_url"} <= cols
    row = conn.execute("SELECT * FROM runs").fetchone()
    assert row["repo"] == "a/b" and row["attempts"] == 2 and row["outcome"] is None


def test_connect_creates_parent_dirs(tmp_path):
    conn = store.connect(str(tmp_path / "x" / "y" / "z.db"))
    assert store.summary(conn)["runs"] == 0


def test_record_run_validation():
    conn = store.connect(":memory:")
    with pytest.raises(ValueError):
        store.record_run(conn, bogus=1)
    with pytest.raises(ValueError):
        store.record_run(conn, outcome="winning")
    rid = store.record_run(conn, repo="a/b", fixed=True, reproduced=False, outcome="fixed")
    row = conn.execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone()
    assert row["fixed"] == 1 and row["reproduced"] == 0 and row["created_at"]


def _seed(conn):
    rr = store.record_run
    rr(conn, outcome="fixed", failure_type="dep", model="m1", attempts=1, seconds=10,
       prompt_tokens=100, completion_tokens=10)
    rr(conn, outcome="fixed", failure_type="lint", model="m1", attempts=3, seconds=30,
       cheat_rejections=1, prompt_tokens=50, completion_tokens=5)
    rr(conn, outcome="not_fixed", failure_type="dep", model="m2", attempts=3, seconds=60)
    rr(conn, outcome="skipped", failure_type="flaky")
    rr(conn, outcome="error")


def test_summary_empty():
    s = store.summary(store.connect(":memory:"))
    assert s["runs"] == 0 and s["fix_rate"] == 0.0 and s["median_seconds"] == 0.0
    assert s["by_type"] == {} and s["by_model"] == {} and s["by_outcome"] == {}


def test_summary_numbers():
    conn = store.connect(":memory:")
    _seed(conn)
    s = store.summary(conn)
    assert (s["runs"], s["attempted"], s["fixed"]) == (5, 3, 2)
    assert s["fix_rate"] == 0.667
    assert (s["cheat_runs"], s["cheat_rate"]) == (1, 0.333)
    assert s["avg_attempts_fixed"] == 2.0
    assert s["median_seconds"] == 30.0
    assert (s["prompt_tokens"], s["completion_tokens"]) == (150, 15)
    assert s["by_type"] == {"dep": {"runs": 2, "fixed": 1}, "lint": {"runs": 1, "fixed": 1}}
    assert s["by_model"] == {"m1": {"runs": 2, "fixed": 2}, "m2": {"runs": 1, "fixed": 0}}
    assert s["by_outcome"] == {"fixed": 2, "not_fixed": 1, "skipped": 1, "error": 1}


def test_recent_runs_order_and_limit():
    conn = store.connect(":memory:")
    for i in range(5):
        store.record_run(conn, repo=f"r{i}", outcome="error")
    rows = store.recent_runs(conn, limit=3)
    assert [r["repo"] for r in rows] == ["r4", "r3", "r2"]
    assert isinstance(rows[0], dict)
