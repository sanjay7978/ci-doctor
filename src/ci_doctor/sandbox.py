"""Docker sandbox: reproduce a failure and verify a patch.

Rules (see docs/ARCHITECTURE.md): python:<ver>-slim image, --cpus 2 --memory 2g,
timeout, network only during dependency install, mount only the repo dir.
Uses the docker CLI via subprocess (honours Docker Desktop's context socket).
"""

from __future__ import annotations

import base64
import logging
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from .config import settings

logger = logging.getLogger(__name__)

_DEP_FILE = re.compile(
    r"^[+-]{3} [ab]/(?:.*/)?(requirements[^/]*\.txt|constraints[^/]*\.txt|"
    r"pyproject\.toml|setup\.py|setup\.cfg)\s*$",
    re.MULTILINE,
)
_RESOURCES = ["--cpus", "2", "--memory", "2g"]
# "-slim" keeps live fixes small; the benchmark uses the full image ("") because old
# pinned packages often lack ARM wheels and must compile (needs gcc).
IMAGE_VARIANT = "-slim"


@dataclass
class RunResult:
    exit_code: int  # 0 = success; -1 = timeout; -2 = patch did not apply
    output: str
    seconds: float
    phase: str = ""  # "install" | "test" | "apply"


class SandboxError(RuntimeError):
    """Clone/setup failure (not a test failure)."""


_DOCKER_DOWN = re.compile(
    r"Cannot connect to the Docker daemon|failed to connect to the docker API"
    r"|error waiting for container", re.IGNORECASE)


def _run(cmd: list[str], timeout: int | None = None, cwd: str | None = None,
         env: dict[str, str] | None = None):
    """Run a command, log it with its duration, return (CompletedProcess, seconds).

    Secrets must go in ``env`` (never in ``cmd``): the command line is logged.
    """
    start = time.monotonic()
    proc = subprocess.run(
        cmd, check=False, cwd=cwd, capture_output=True, text=True, timeout=timeout,
        errors="replace", env={**os.environ, **env} if env else None,
    )
    secs = time.monotonic() - start
    logger.info("%s -> %d in %.1fs", " ".join(cmd[:4]), proc.returncode, secs)
    return proc, secs


def _docker_run(args: list[str], name: str, phase: str, timeout: int | None) -> RunResult:
    """Run `docker run` with a timeout; kill the container on expiry."""
    timeout = timeout or settings.sandbox_timeout
    start = time.monotonic()
    try:
        proc, secs = _run(["docker", "run", "--name", name, *args], timeout=timeout)
    except subprocess.TimeoutExpired as e:
        subprocess.run(["docker", "kill", name], check=False, capture_output=True)
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        secs = time.monotonic() - start
        return RunResult(-1, f"{out}\n[timeout after {timeout}s]", secs, phase)
    output = proc.stdout + proc.stderr
    if proc.returncode == 125 or _DOCKER_DOWN.search(output):
        # 125 = docker itself failed (not the command inside): infrastructure, not a test result
        raise SandboxError(f"Docker failed (exit {proc.returncode}): {output.strip()[-500:]}")
    return RunResult(proc.returncode, output, secs, phase)


def check_docker() -> None:
    """Raise SandboxError unless the Docker daemon answers."""
    try:
        proc, _ = _run(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SandboxError(f"Docker is not available: {e}") from e
    if proc.returncode != 0:
        raise SandboxError("Docker is not running (start Docker Desktop): "
                           + proc.stderr.strip()[-300:])


def _rm(name: str) -> None:
    subprocess.run(["docker", "rm", "-f", name], check=False, capture_output=True)


def _redact(text: str, secret: str) -> str:
    if not secret:
        return text
    b64 = base64.b64encode(f"x-access-token:{secret}".encode()).decode()
    return text.replace(secret, "***").replace(b64, "***")


def prepare(repo: str, sha: str, workdir: str = "workdir") -> str:
    """Clone owner/name at sha into workdir; return the absolute repo path."""
    from .github_client import _token

    owner, name = repo.split("/", 1)
    dest = Path(workdir).resolve() / f"{owner}_{name}_{sha[:7]}"
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    token = _token()  # "" for public-only use
    env = None
    if token:  # via git's env config so the token is never in argv, logs or .git/config
        auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraHeader",
               "GIT_CONFIG_VALUE_0": f"Authorization: Basic {auth}"}
    url = f"https://github.com/{repo}.git"
    git = ["git", "-C", str(dest)]
    # Shallow: only the commit and its parent (the agent reads the last commit's diff).
    shallow = ((["git", "init", "-q", str(dest)], None),
               ([*git, "fetch", "-q", "--depth", "2", url, sha], env),
               ([*git, "checkout", "-q", "FETCH_HEAD"], None))
    full = ((["git", "clone", "-q", url, str(dest)], env),
            ([*git, "checkout", "-q", sha], None))
    for steps in (shallow, full):  # some servers refuse fetching a bare sha: fall back
        error = ""
        for cmd, step_env in steps:
            proc, _ = _run(cmd, timeout=settings.sandbox_timeout, env=step_env)
            if proc.returncode != 0:
                error = _redact(f"git {cmd[1] if cmd[1] != '-C' else cmd[3]} failed: "
                                f"{proc.stderr.strip()}", token)
                break
        if not error:
            return str(dest)
        logger.info("%s", error)
        shutil.rmtree(dest, ignore_errors=True)
    raise SandboxError(error)


def default_install_command(repo_path: str) -> str:
    """Build a pip install shell command from what the repo root declares."""
    root = Path(repo_path)
    pip = "pip install -q --disable-pip-version-check --no-input"
    parts: list[str] = []
    reqs = sorted(root.glob("requirements*.txt"))
    for r in reqs:
        parts.append(f"{pip} -r {shlex.quote(r.name)}")
    has_pyproject = (root / "pyproject.toml").exists()
    if (root / "setup.py").exists() or (
        has_pyproject and "[build-system]" in (root / "pyproject.toml").read_text(errors="ignore")
    ):
        parts.append(f"({pip} -e '.[dev,test]' || {pip} -e .)")
    if not any("pytest" in r.read_text(errors="ignore") for r in reqs):
        parts.append(f"{pip} pytest")
    return " && ".join(parts)


_USES_MAKE = re.compile(r"(?:^|[\s;&|(])make(?:\s|$)", re.MULTILINE)
_APT_MAKE = ("(command -v make >/dev/null 2>&1 || (apt-get update -qq && "
             "apt-get install -y -qq --no-install-recommends make >/dev/null))")


def with_system_tools(repo_path: str, command: str, install_cmd: str | None) -> str | None:
    """Add OS tools the command needs (slim images lack `make`) to the install phase."""
    if not _USES_MAKE.search(command):
        return install_cmd
    return f"{_APT_MAKE} && {install_cmd or default_install_command(repo_path)}"


def build_env(
    repo_path: str,
    install_cmd: str | None = None,
    python_version: str = "3.11",
    timeout: int | None = None,
) -> tuple[str, RunResult]:
    """Phase 1 (network on): install deps, commit the container as an image."""
    install_cmd = install_cmd or default_install_command(repo_path)
    tag = uuid.uuid4().hex[:8]
    name = f"cidoc-{tag}"
    args = [
        *_RESOURCES, "-v", f"{repo_path}:/work", "-w", "/work",
        f"python:{python_version}{IMAGE_VARIANT}", "bash", "-c", install_cmd,
    ]  # fmt: skip
    try:
        result = _docker_run(args, name, "install", timeout)
        image = ""
        if result.exit_code == 0:
            image = f"cidoc-env:{tag}"
            proc, _ = _run(["docker", "commit", name, image])
            if proc.returncode != 0:
                raise SandboxError(f"docker commit failed: {proc.stderr.strip()}")
    finally:
        _rm(name)
    return image, result


def run_in_env(image: str, repo_path: str, command: str, timeout: int | None = None) -> RunResult:
    """Phase 2 (network off): run `command` in the prepared image."""
    name = f"cidoc-{uuid.uuid4().hex[:8]}"
    args = [
        "--rm", "--network", "none", *_RESOURCES, "-e", "PYTHONDONTWRITEBYTECODE=1",
        "-v", f"{repo_path}:/work", "-w", "/work", image, "bash", "-c", command,
    ]  # fmt: skip
    try:
        return _docker_run(args, name, "test", timeout)
    finally:
        _rm(name)


def reproduce(
    repo_path: str, command: str, install_cmd: str | None = None, python_version: str = "3.11"
) -> tuple[str, RunResult]:
    """Install then run `command`; a failed install is itself the reproduction."""
    image, install = build_env(repo_path, install_cmd, python_version)
    if not image:
        return "", install
    return image, run_in_env(image, repo_path, command)


def apply_patch(repo_path: str, diff: str) -> RunResult:
    """`git apply` the diff on the host; exit_code -2 if it does not apply."""
    if not diff.endswith("\n"):
        diff += "\n"
    with tempfile.NamedTemporaryFile("w", suffix=".diff", delete=False) as f:
        f.write(diff)
    try:
        proc, secs = _run(
            ["git", "apply", "--recount", "--whitespace=nowarn", f.name], cwd=repo_path
        )
    finally:
        Path(f.name).unlink(missing_ok=True)
    if proc.returncode != 0:
        return RunResult(-2, proc.stderr + proc.stdout, secs, "apply")
    return RunResult(0, "", secs, "apply")


def reset(repo_path: str) -> None:
    """Restore a pristine checkout between attempts."""
    _run(["git", "checkout", "--", "."], cwd=repo_path)
    _run(["git", "clean", "-fdq", "-e", "*.egg-info"], cwd=repo_path)


def touches_dependencies(diff: str) -> bool:
    """True if the diff modifies dependency/packaging files."""
    return bool(_DEP_FILE.search(diff))


SUITE_COMMAND = "python -m pytest -q -rfE -p no:cacheprovider"
_SUITE_COMMANDS = {"pytest", "pytest -q", "python -m pytest", "python -m pytest -q"}
_FAILED_LINE = re.compile(r"^(?:FAILED|ERROR) (\S+)", re.MULTILINE)
# pytest exit codes: 0 all passed, 1 some tests failed, 5 no tests collected;
# 2/3/4 (interrupted, internal error, usage error) mean we don't know which tests fail.
_PYTEST_KNOWN = {0, 1, 5}


class NoSuite(frozenset):
    """Baseline when the job's environment has no pytest: the suite check is skipped."""


NO_SUITE = NoSuite()


def failing_tests(output: str) -> set[str]:
    """Test ids from pytest's `-rfE` short summary (FAILED/ERROR lines)."""
    return set(_FAILED_LINE.findall(output))


def suite_baseline(repo_path: str, image: str) -> set[str] | None:
    """Tests that already fail before any patch, or None if the suite can't tell us.

    None means "unknown": the patch must then make the whole suite pass (strict mode).
    """
    if not image:
        return None
    run = run_in_env(image, repo_path, SUITE_COMMAND)
    if _NO_PYTEST.search(run.output):
        logger.info("baseline: pytest not installed in this env; suite check will be skipped")
        return NO_SUITE
    if run.exit_code not in _PYTEST_KNOWN:
        logger.info("baseline suite exit %d: no baseline, strict mode", run.exit_code)
        return None
    failing = failing_tests(run.output)
    if run.exit_code == 1 and not failing:  # failed but the summary didn't parse
        return None
    logger.info("baseline: %d test(s) already failing", len(failing))
    return failing


_NO_PYTEST = re.compile(r"No module named pytest\b")


def _check_suite(run: RunResult, baseline: set[str] | None) -> RunResult:
    """Turn a full-suite run into pass/fail: only NEW failures count when a baseline exists."""
    if run.exit_code == 5:  # no tests collected: nothing to regress
        run.exit_code = 0
    if run.exit_code != 0 and _NO_PYTEST.search(run.output):
        # e.g. a lint job that installs only ruff: this job's env can't run the tests
        run.output += "\n[ci-doctor] pytest is not installed in this job's environment: " \
                      "suite check skipped"
        run.exit_code = 0
        return run
    if run.exit_code != 1 or baseline is None:
        return run
    failing = failing_tests(run.output)
    if not failing:  # exit 1 but the summary didn't parse: be strict
        return run
    new = failing - baseline
    if not new:
        run.output += f"\n[ci-doctor] only tests that already failed before the patch still fail " \
                      f"({len(baseline)} in baseline): no regression"
        run.exit_code = 0
        return run
    run.output += ("\n[ci-doctor] REGRESSION: the patch broke test(s) that passed before: "
                   + ", ".join(sorted(new)))
    return run


def apply_and_test(
    repo_path: str,
    image: str,
    diff: str,
    command: str,
    install_cmd: str | None = None,
    python_version: str = "3.11",
    full_suite: bool = True,
    baseline: set[str] | None = None,
) -> tuple[str, RunResult]:
    """Reset, apply the diff, rebuild env if needed, run command then the full suite.

    With a ``baseline`` (tests already failing before the patch), the suite passes when
    no test outside the baseline fails; without one, the whole suite must pass.
    """
    reset(repo_path)
    applied = apply_patch(repo_path, diff)
    if applied.exit_code != 0:
        return image, applied
    if touches_dependencies(diff) or not image:
        image, install = build_env(repo_path, install_cmd, python_version)
        if not image:
            return "", install
    result = run_in_env(image, repo_path, command)
    if full_suite and result.exit_code == 0 and command.strip() not in _SUITE_COMMANDS:
        full = _check_suite(run_in_env(image, repo_path, SUITE_COMMAND), baseline)
        full.output = f"{result.output}\n{full.output}"
        full.seconds += result.seconds
        result = full
    return image, result


def cleanup_image(image: str) -> None:
    """Remove an environment image, ignoring errors."""
    if image:
        subprocess.run(["docker", "rmi", "-f", image], check=False, capture_output=True)
