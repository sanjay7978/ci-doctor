import json
import subprocess

import httpx
import pytest

from ci_doctor import github_client as gh


@pytest.fixture(autouse=True)
def _fake_token(monkeypatch):
    monkeypatch.setattr(gh, "_token", lambda: "tok")


def _transport(routes: dict[str, httpx.Response]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer tok"
        return routes.get(request.url.path, httpx.Response(404, json={"message": "Not Found"}))

    return httpx.MockTransport(handler)


def test_list_failed_runs():
    run = {"id": 1, "name": "CI", "head_sha": "abc", "head_branch": "main", "event": "push",
           "created_at": "2026-01-01T00:00:00Z", "html_url": "u", "extra": "dropped"}
    t = _transport({"/repos/o/r/actions/runs": httpx.Response(200, json={"workflow_runs": [run]})})
    runs = gh.list_failed_runs("o/r", limit=5, transport=t)
    assert runs == [{k: v for k, v in run.items() if k != "extra"}]


def test_get_failed_job_picks_job_step_and_log():
    jobs = {"jobs": [
        {"id": 10, "name": "lint", "conclusion": "success", "steps": []},
        {"id": 11, "name": "test", "conclusion": "failure", "steps": [
            {"name": "Set up", "conclusion": "success"},
            {"name": "Run pytest", "conclusion": "failure"},
        ]},
    ]}
    t = _transport({
        "/repos/o/r/actions/runs/7": httpx.Response(200, json={"head_sha": "abc", "head_branch": "dev"}),
        "/repos/o/r/actions/runs/7/jobs": httpx.Response(200, json=jobs),
        "/repos/o/r/actions/jobs/11/logs": httpx.Response(200, text="boom log"),
    })
    job = gh.get_failed_job("o/r", 7, transport=t)
    assert (job.job_id, job.job_name, job.failed_step) == (11, "test", "Run pytest")
    assert (job.head_sha, job.branch, job.log) == ("abc", "dev", "boom log")


def test_no_failed_job():
    t = _transport({
        "/repos/o/r/actions/runs/7": httpx.Response(200, json={}),
        "/repos/o/r/actions/runs/7/jobs": httpx.Response(
            200, json={"jobs": [{"id": 1, "name": "x", "conclusion": "success"}]}),
    })
    with pytest.raises(gh.GitHubError, match="No failed job"):
        gh.get_failed_job("o/r", 7, transport=t)


def test_http_error_message():
    t = _transport({})
    with pytest.raises(gh.GitHubError, match="404.*Not Found"):
        gh.list_failed_runs("o/r", transport=t)


def test_logs_need_token(monkeypatch):
    monkeypatch.setattr(gh, "_token", lambda: "")
    with pytest.raises(gh.GitHubError, match="GITHUB_TOKEN"):
        gh.get_failed_job("o/r", 7)


def test_get_failed_job_pull_number_and_run_url():
    run = {"head_sha": "abc", "head_branch": "dev", "html_url": "https://x/run/7",
           "pull_requests": [{"number": 42}, {"number": 43}]}
    t = _transport({
        "/repos/o/r/actions/runs/7": httpx.Response(200, json=run),
        "/repos/o/r/actions/runs/7/jobs": httpx.Response(
            200, json={"jobs": [{"id": 1, "name": "t", "conclusion": "failure"}]}),
        "/repos/o/r/actions/jobs/1/logs": httpx.Response(200, text="log"),
    })
    job = gh.get_failed_job("o/r", 7, transport=t)
    assert (job.pull_number, job.run_url) == (42, "https://x/run/7")


def _git(path, *args):
    subprocess.run(["git", *args], cwd=path, check=True, capture_output=True)


def test_read_changes(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "a@b.c")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / ".gitignore").write_text("ignored.txt\n")
    (tmp_path / "a.py").write_text("old\n")
    (tmp_path / "gone.py").write_text("bye\n")
    (tmp_path / "mv.py").write_text("same\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "init")
    (tmp_path / "a.py").write_text("new\n")
    (tmp_path / "gone.py").unlink()
    _git(tmp_path, "mv", "mv.py", "moved.py")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.py").write_text("added\n")
    (tmp_path / "ignored.txt").write_text("x")
    (tmp_path / "pkg.egg-info").mkdir()
    (tmp_path / "pkg.egg-info" / "PKG-INFO").write_text("x")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "a.pyc").write_text("x")
    assert gh.read_changes(str(tmp_path)) == {
        "a.py": "new\n", "gone.py": None, "mv.py": None, "moved.py": "same\n",
        "sub/b.py": "added\n",
    }


def _recording(routes, calls):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, request.url.path, body))
        return routes(request)

    return httpx.MockTransport(handler)


def _happy(request: httpx.Request) -> httpx.Response:
    p = request.url.path
    if p.endswith("/git/commits/head1"):
        return httpx.Response(200, json={"tree": {"sha": "tree0"}})
    if p.endswith("/git/blobs"):
        return httpx.Response(201, json={"sha": "blob1"})
    if p.endswith("/git/trees"):
        return httpx.Response(201, json={"sha": "tree1"})
    if p.endswith("/git/commits"):
        return httpx.Response(201, json={"sha": "commit1"})
    if p.endswith("/git/refs"):
        return httpx.Response(201, json={})
    if p.endswith("/pulls"):
        return httpx.Response(201, json={"html_url": "https://x/pull/9"})
    return httpx.Response(404, json={"message": "Not Found"})


def test_open_fix_pr_happy_path():
    calls: list = []
    url = gh.open_fix_pr(
        "o/r", "main", "head1", {"a.py": "new", "old.py": None}, "T", "B", "ci-doctor/fix-1",
        transport=_recording(_happy, calls),
    )
    assert url == "https://x/pull/9"
    assert [(m, p.removeprefix("/repos/o/r")) for m, p, _ in calls] == [
        ("GET", "/git/commits/head1"), ("POST", "/git/blobs"), ("POST", "/git/trees"),
        ("POST", "/git/commits"), ("POST", "/git/refs"), ("POST", "/pulls"),
    ]
    assert calls[1][2] == {"content": "new", "encoding": "utf-8"}
    assert calls[2][2] == {"base_tree": "tree0", "tree": [
        {"path": "a.py", "mode": "100644", "type": "blob", "sha": "blob1"},
        {"path": "old.py", "mode": "100644", "type": "blob", "sha": None},
    ]}
    assert calls[3][2] == {"message": "T", "tree": "tree1", "parents": ["head1"]}
    assert calls[4][2] == {"ref": "refs/heads/ci-doctor/fix-1", "sha": "commit1"}
    assert calls[5][2] == {"title": "T", "body": "B", "head": "ci-doctor/fix-1", "base": "main",
                           "maintainer_can_modify": True}
    assert not any("merge" in p for _, p, _ in calls)


def _exists(open_prs):
    def routes(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/git/refs") and request.method == "POST":
            return httpx.Response(422, json={"message": "Reference already exists"})
        if request.method == "PATCH":
            return httpx.Response(200, json={})
        if request.url.path.endswith("/pulls") and request.method == "GET":
            assert request.url.params["head"] == "o:ci-doctor/fix-1"
            assert request.url.params["state"] == "open"
            return httpx.Response(200, json=open_prs)
        return _happy(request)

    return routes


def test_open_fix_pr_ref_exists_with_open_pr():
    calls: list = []
    url = gh.open_fix_pr("o/r", "main", "head1", {"a.py": "x"}, "T", "B", "ci-doctor/fix-1",
                         transport=_recording(_exists([{"html_url": "https://x/pull/3"}]), calls))
    assert url == "https://x/pull/3"
    assert not any(m == "POST" and p.endswith("/pulls") for m, p, _ in calls)


def test_open_fix_pr_ref_exists_no_pr_forces_ref():
    calls: list = []
    url = gh.open_fix_pr("o/r", "main", "head1", {"a.py": "x"}, "T", "B", "ci-doctor/fix-1",
                         transport=_recording(_exists([]), calls))
    assert url == "https://x/pull/9"
    patch = next(c for c in calls if c[0] == "PATCH")
    assert patch[1] == "/repos/o/r/git/refs/heads/ci-doctor/fix-1"
    assert patch[2] == {"sha": "commit1", "force": True}


def test_open_fix_pr_error_message():
    def routes(request):
        return httpx.Response(403, json={"message": "Resource not accessible"})

    with pytest.raises(gh.GitHubError, match="403.*Resource not accessible"):
        gh.open_fix_pr("o/r", "main", "h", {}, "T", "B", "b", transport=_recording(routes, []))


def test_comment_on_pr_commit_and_error():
    calls: list = []
    t = _recording(lambda r: httpx.Response(201, json={"html_url": "https://x/c"}), calls)
    assert gh.comment("o/r", "hi", sha="abc", pull_number=5, transport=t) == "https://x/c"
    assert gh.comment("o/r", "yo", sha="abc", transport=t) == "https://x/c"
    assert calls == [
        ("POST", "/repos/o/r/issues/5/comments", {"body": "hi"}),
        ("POST", "/repos/o/r/commits/abc/comments", {"body": "yo"}),
    ]
    with pytest.raises(gh.GitHubError):
        gh.comment("o/r", "x", transport=t)


def test_file_modes_keeps_executable_bit(tmp_path):
    (tmp_path / "run.sh").write_text("#!/bin/sh\n")
    (tmp_path / "run.sh").chmod(0o755)
    (tmp_path / "a.py").write_text("x = 1\n")
    diff = ("diff --git a/run.sh b/run.sh\n--- a/run.sh\n+++ b/run.sh\n"
            "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n"
            "diff --git a/gone.py b/gone.py\ndeleted file mode 100644\n")
    assert gh.file_modes(str(tmp_path), diff) == {"run.sh": "100755", "a.py": "100644"}
