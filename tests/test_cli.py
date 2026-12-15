"""The `fix` command end to end, with GitHub, Docker and the LLM faked."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ci_doctor import agent, cli, github_client, sandbox, store

LOG = """2026-01-01T00:00:00Z ##[group]Run pytest -q
2026-01-01T00:00:01Z E   ModuleNotFoundError: No module named 'shop.util'
2026-01-01T00:00:01Z ##[error]Process completed with exit code 1.
"""
DIFF = "--- a/shop/cart.py\n+++ b/shop/cart.py\n@@ -1 +1 @@\n-from shop.util import x\n+x = 1\n"


def _job(branch: str = "main") -> github_client.FailedJob:
    return github_client.FailedJob(
        repo="o/r", run_id=7, job_id=1, job_name="test", head_sha="abc1234", branch=branch,
        failed_step="Run pytest", log=LOG, pull_number=None, run_url="https://gh/run/7")


@pytest.fixture
def fake(monkeypatch, tmp_path):
    calls: dict = {"pr": [], "comment": []}
    monkeypatch.setattr(github_client, "get_failed_job", lambda repo, run_id: _job())
    monkeypatch.setattr(cli.log_parser, "failing_command", lambda log: "pytest -q")
    monkeypatch.setattr(cli.log_parser, "signatures_match", lambda a, b: True)
    monkeypatch.setattr(sandbox, "check_docker", lambda: None)
    monkeypatch.setattr(sandbox, "prepare", lambda repo, sha: str(tmp_path))
    monkeypatch.setattr(sandbox, "reproduce", lambda *a: (
        "img", sandbox.RunResult(1, "E   ModuleNotFoundError: No module named 'shop.util'",
                                 1.0, "test")))
    monkeypatch.setattr(sandbox, "suite_baseline", lambda path, image: set())
    monkeypatch.setattr(sandbox, "cleanup_image", lambda image: None)
    monkeypatch.setattr(cli, "get_llm", lambda provider, model: object())
    monkeypatch.setattr(github_client, "read_changes", lambda path: {
        "shop/cart.py": "x = 1\n", ".coverage": "junk"})

    def open_fix_pr(repo, base, sha, files, title, body, branch, modes=None):
        calls["pr"].append({"files": files, "branch": branch, "base": base, "body": body})
        return "https://gh/pull/1"

    def comment(repo, body, *, sha="", pull_number=None):
        calls["comment"].append(body)
        return "https://gh/comment/1"

    monkeypatch.setattr(github_client, "open_fix_pr", open_fix_pr)
    monkeypatch.setattr(github_client, "comment", comment)
    calls["db"] = str(tmp_path / "runs.db")
    return calls


def _repair(fixed: bool):
    def repair(*a, **k):
        attempt = agent.Attempt(1, "fixed" if fixed else "failed", "drop the bad import", DIFF,
                                prompt_tokens=100, completion_tokens=20)
        return agent.RepairResult(fixed=fixed, attempts=1, diff=DIFF if fixed else "",
                                  explanation="Drop the bad import", history=[attempt],
                                  image="img", model="fake-model")
    return repair


def _invoke(db: str, *extra: str):
    return CliRunner().invoke(cli.app, ["fix", "o/r", "--run-id", "7", "--db", db, *extra])


def _last_run(db: str) -> dict:
    with closing(store.connect(db)) as conn:
        return store.recent_runs(conn, limit=1)[0]


def test_fixed_opens_pr_with_only_diff_files_and_logs_run(fake, monkeypatch):
    monkeypatch.setattr(agent, "repair", _repair(True))
    res = _invoke(fake["db"], "--report")
    assert res.exit_code == 0, res.output
    (pr,) = fake["pr"]
    assert pr["files"] == {"shop/cart.py": "x = 1\n"}  # sandbox leftovers are not committed
    assert pr["branch"] == "ci-doctor/fix-7" and pr["base"] == "main"
    assert "full test suite) passes" in pr["body"] and not fake["comment"]
    run = _last_run(fake["db"])
    assert run["outcome"] == "fixed" and run["fixed"] == 1 and run["pr_url"] == "https://gh/pull/1"
    assert run["reproduced"] == 1 and run["prompt_tokens"] == 100 and run["model"] == "fake-model"


def test_without_report_nothing_is_posted(fake, monkeypatch):
    monkeypatch.setattr(agent, "repair", _repair(True))
    assert _invoke(fake["db"]).exit_code == 0
    assert not fake["pr"] and not fake["comment"]
    assert _last_run(fake["db"])["pr_url"] is None


def test_not_fixed_posts_diagnosis(fake, monkeypatch):
    monkeypatch.setattr(agent, "repair", _repair(False))
    res = _invoke(fake["db"], "--report")
    assert res.exit_code == 2
    (body,) = fake["comment"]
    assert "No verified fix after 1 attempt" in body and not fake["pr"]
    run = _last_run(fake["db"])
    assert run["outcome"] == "not_fixed" and run["comment_url"] == "https://gh/comment/1"


def test_own_branch_is_skipped(fake, monkeypatch):
    monkeypatch.setattr(github_client, "get_failed_job", lambda r, i: _job("ci-doctor/fix-3"))
    monkeypatch.setattr(sandbox, "prepare", lambda *a: pytest.fail("must not clone"))
    res = _invoke(fake["db"], "--report")
    assert res.exit_code == 0 and _last_run(fake["db"])["outcome"] == "skipped"


def test_sandbox_error_is_logged(fake, monkeypatch):
    def boom(*a):
        raise sandbox.SandboxError("Docker is not running")
    monkeypatch.setattr(sandbox, "prepare", boom)
    res = _invoke(fake["db"], "--report")
    assert res.exit_code == 1
    run = _last_run(fake["db"])
    assert run["outcome"] == "error" and "Docker is not running" in run["notes"]


def test_stats(fake, monkeypatch):
    monkeypatch.setattr(agent, "repair", _repair(True))
    _invoke(fake["db"])
    res = CliRunner().invoke(cli.app, ["stats", "--db", fake["db"]])
    assert res.exit_code == 0 and "fixed: 1 (100%)" in res.output
    assert CliRunner().invoke(cli.app, ["stats", "--db", str(Path(fake["db"]).with_name("x.db"))
                                        ]).exit_code == 1
