from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ci_doctor import sandbox


def _docker_ok() -> bool:
    try:
        return subprocess.run(["docker", "info"], check=False, capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


needs_docker = pytest.mark.skipif(not _docker_ok(), reason="docker not available")


def _git(path: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=path, check=True, capture_output=True,
    )  # fmt: skip


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    (tmp_path / "a.txt").write_text("hello\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "init")
    return tmp_path


DIFF = """--- a/a.txt
+++ b/a.txt
@@ -1 +1 @@
-hello
+world
"""


def test_default_install_command(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text("requests\n")
    (tmp_path / "pyproject.toml").write_text("[build-system]\nrequires=['setuptools']\n")
    cmd = sandbox.default_install_command(str(tmp_path))
    assert "-r requirements.txt" in cmd and "-e" in cmd and cmd.endswith("--no-input pytest")
    assert " && " in cmd


def test_default_install_no_extra_pytest(tmp_path: Path):
    (tmp_path / "requirements.txt").write_text("pytest==8.3.3\n")
    cmd = sandbox.default_install_command(str(tmp_path))
    assert "install -q --disable-pip-version-check --no-input pytest" not in cmd
    assert "-e" not in cmd


def test_touches_dependencies():
    assert sandbox.touches_dependencies("--- a/requirements-dev.txt\n+++ b/requirements-dev.txt\n")
    assert sandbox.touches_dependencies("--- a/pyproject.toml\n+++ b/pyproject.toml\n")
    assert not sandbox.touches_dependencies(DIFF)


def test_apply_patch_and_reset(git_repo: Path):
    assert sandbox.apply_patch(str(git_repo), DIFF).exit_code == 0
    assert (git_repo / "a.txt").read_text() == "world\n"
    sandbox.reset(str(git_repo))
    assert (git_repo / "a.txt").read_text() == "hello\n"


def test_apply_patch_bad_diff(git_repo: Path):
    res = sandbox.apply_patch(str(git_repo), DIFF.replace("-hello", "-nope"))
    assert res.exit_code == -2 and res.phase == "apply" and res.output


@pytest.fixture
def failing_repo(git_repo: Path) -> Path:
    (git_repo / "requirements.txt").write_text("pytest==8.3.3\n")
    (git_repo / "test_x.py").write_text("def test_x():\n    assert 1 + 1 == 3\n")
    _git(git_repo, "add", ".")
    _git(git_repo, "commit", "-qm", "failing")
    return git_repo


FIX = """--- a/test_x.py
+++ b/test_x.py
@@ -1,2 +1,2 @@
 def test_x():
-    assert 1 + 1 == 3
+    assert 1 + 1 == 2
"""


@pytest.mark.docker
@needs_docker
def test_reproduce_fix_and_network_off(failing_repo: Path):
    repo = str(failing_repo)
    image, res = sandbox.reproduce(repo, "pytest -q")
    try:
        assert image and res.exit_code != 0 and "assert 1 + 1 == 3" in res.output
        image, res = sandbox.apply_and_test(repo, image, FIX, "pytest -q")
        assert res.exit_code == 0, res.output
        net = sandbox.run_in_env(
            image, repo,
            "python -c \"import urllib.request; "
            "urllib.request.urlopen('https://pypi.org', timeout=5)\"",
        )  # fmt: skip
        assert net.exit_code != 0
    finally:
        sandbox.cleanup_image(image)


def test_prepare_never_exposes_token(monkeypatch, caplog, tmp_path):
    import base64
    import logging

    from ci_doctor import github_client

    token = "ghp_SECRETSECRETSECRET"
    b64 = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    monkeypatch.setattr(github_client, "_token", lambda: token)
    calls = []

    def fake_run(cmd, **kw):
        calls.append((cmd, kw.get("env") or {}))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
    with caplog.at_level(logging.DEBUG):
        sandbox.prepare("o/r", "abc1234", workdir=str(tmp_path))
    argv = " ".join(" ".join(cmd) for cmd, _ in calls)
    assert token not in argv and b64 not in argv
    assert token not in caplog.text and b64 not in caplog.text
    git_calls = [(cmd, env) for cmd, env in calls if cmd[0] == "git"]
    fetch = next(env for cmd, env in git_calls if "fetch" in cmd)
    assert b64 in fetch["GIT_CONFIG_VALUE_0"]  # the fetch is authenticated via env
    assert all("GIT_CONFIG_VALUE_0" not in env  # init/checkout get no credentials
               for cmd, env in git_calls if "fetch" not in cmd)
    assert any("--depth" in cmd for cmd, _ in git_calls)  # shallow by default


@pytest.mark.parametrize(("code", "out"), [
    (125, "docker: Error response from daemon: oops"),
    (1, "failed to connect to the docker API at unix:///x.sock"),
])
def test_docker_infra_failure_raises(monkeypatch, code, out):
    monkeypatch.setattr(sandbox.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, code, "", out))
    with pytest.raises(sandbox.SandboxError, match="Docker failed"):
        sandbox.run_in_env("img", "/tmp", "pytest -q")


def test_test_failure_is_not_infra(monkeypatch):
    monkeypatch.setattr(sandbox.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "1 failed", ""))
    assert sandbox.run_in_env("img", "/tmp", "pytest -q").exit_code == 1


SUITE_OUT = """F.F
=========================== short test summary info ============================
FAILED tests/test_a.py::test_x - assert 1 == 2
FAILED tests/test_b.py::test_y[param-1] - KeyError: 'k'
ERROR tests/test_c.py - ImportError: cannot import name 'z'
2 failed, 1 passed, 1 error in 0.12s
"""


def test_failing_tests_parses_summary():
    assert sandbox.failing_tests(SUITE_OUT) == {
        "tests/test_a.py::test_x", "tests/test_b.py::test_y[param-1]", "tests/test_c.py"}
    assert sandbox.failing_tests("3 passed in 0.1s") == set()


def _run(code: int, out: str = SUITE_OUT) -> sandbox.RunResult:
    return sandbox.RunResult(code, out, 1.0, "test")


def test_check_suite_only_new_failures_count():
    old = sandbox.failing_tests(SUITE_OUT)
    assert sandbox._check_suite(_run(1), old).exit_code == 0          # same failures as before
    assert sandbox._check_suite(_run(1), old | {"extra"}).exit_code == 0  # some got fixed
    res = sandbox._check_suite(_run(1), {"tests/test_a.py::test_x"})
    assert res.exit_code == 1 and "REGRESSION" in res.output and "test_c.py" in res.output


def test_check_suite_strict_without_baseline_or_summary():
    assert sandbox._check_suite(_run(1), None).exit_code == 1          # no baseline: strict
    assert sandbox._check_suite(_run(1, "1 failed"), set()).exit_code == 1  # unparsed: strict
    assert sandbox._check_suite(_run(2), set()).exit_code == 2         # collection error
    assert sandbox._check_suite(_run(5, "no tests ran"), None).exit_code == 0
    assert sandbox._check_suite(_run(0, "3 passed"), None).exit_code == 0


def test_suite_baseline(monkeypatch):
    calls = []
    def fake(image, repo, cmd, timeout=None):
        calls.append(cmd)
        return outputs.pop(0)
    monkeypatch.setattr(sandbox, "run_in_env", fake)
    outputs = [_run(1), _run(2, "Interrupted: 1 error"), _run(1, "1 failed"), _run(0, "3 passed")]
    assert sandbox.suite_baseline("r", "img") == sandbox.failing_tests(SUITE_OUT)
    assert sandbox.suite_baseline("r", "img") is None   # collection error: unknown
    assert sandbox.suite_baseline("r", "img") is None   # summary missing: unknown
    assert sandbox.suite_baseline("r", "img") == set()
    assert sandbox.suite_baseline("r", "") is None and len(calls) == 4
    assert "-rfE" in calls[0]


@pytest.mark.docker
@needs_docker
def test_baseline_allows_preexisting_failure_but_catches_regression(git_repo: Path):
    (git_repo / "requirements.txt").write_text("pytest==8.3.3\n")
    (git_repo / "lib.py").write_text("x=1\n")
    (git_repo / "test_old.py").write_text("def test_old():\n    assert False\n")
    (git_repo / "test_lib.py").write_text("import lib\n\ndef test_lib():\n    assert lib.x == 1\n")
    _git(git_repo, "add", ".")
    _git(git_repo, "commit", "-qm", "lint error + unrelated failing test")
    repo = str(git_repo)
    lint = "python -c \"import sys; sys.exit(0 if 'x = 1' in open('lib.py').read() else 1)\""
    image, _ = sandbox.reproduce(repo, lint)
    try:
        baseline = sandbox.suite_baseline(repo, image)
        assert baseline == {"test_old.py::test_old"}
        good = "--- a/lib.py\n+++ b/lib.py\n@@ -1 +1 @@\n-x=1\n+x = 1\n"
        image, res = sandbox.apply_and_test(repo, image, good, lint, baseline=baseline)
        assert res.exit_code == 0, res.output
        bad = "--- a/lib.py\n+++ b/lib.py\n@@ -1 +1,2 @@\n-x=1\n+x = 1\n+x = 2\n"
        image, res = sandbox.apply_and_test(repo, image, bad, lint, baseline=baseline)
        assert res.exit_code == 1 and "REGRESSION" in res.output and "test_lib" in res.output
    finally:
        sandbox.cleanup_image(image)


def test_check_suite_skipped_when_env_has_no_pytest(monkeypatch):
    out = "/usr/local/bin/python: No module named pytest"
    res = sandbox._check_suite(_run(1, out), None)
    assert res.exit_code == 0 and "suite check skipped" in res.output
    monkeypatch.setattr(sandbox, "run_in_env", lambda *a, **k: _run(1, out))
    assert sandbox.suite_baseline("r", "img") == set()


def test_no_suite_baseline_is_distinguishable(monkeypatch):
    monkeypatch.setattr(sandbox, "run_in_env",
                        lambda *a, **k: _run(1, "/usr/local/bin/python: No module named pytest"))
    base = sandbox.suite_baseline("r", "img")
    assert isinstance(base, sandbox.NoSuite) and not base
    assert not isinstance(sandbox.failing_tests(""), sandbox.NoSuite)
