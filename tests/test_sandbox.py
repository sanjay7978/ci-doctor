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
    assert b64 in calls[0][1]["GIT_CONFIG_VALUE_0"]  # clone is authenticated via env
    assert "GIT_CONFIG_VALUE_0" not in calls[1][1]   # checkout gets no credentials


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
