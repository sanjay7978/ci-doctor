"""Benchmark: JetBrains Long Code Arena "CI builds repair" (Python), run locally.

Each case is a real failed GitHub Actions job: the failing step's log, the workflow file,
the failing commit and the human fix. We run CI Doctor's normal pipeline on it in the
Docker sandbox. "Fixed" means verified in the sandbox (the failing command passes and no
test regresses) - not the official LCA check, which re-runs the workflow on GitHub.
Dataset: https://huggingface.co/datasets/JetBrains-Research/lca-ci-builds-repair
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import classifier, log_parser
from .github_client import FailedJob

DATA = Path("benchmark/data/lca/test.parquet")
URL = ("https://huggingface.co/datasets/JetBrains-Research/lca-ci-builds-repair/resolve/main/"
       "data/python/test-00000-of-00001.parquet")

_STEP_FILE = re.compile(r"^(?P<job>[^/]+)/(?P<num>\d+)_(?P<name>.+)\.txt$")
_INSTALL_LINE = re.compile(
    r"^\s*(?:python3? -m )?(?:pip3?|uv pip) install\b|^\s*(?:poetry|pipenv) install\b")
_NEEDS_NETWORK = re.compile(r"(?:^|\s|&&)(?:tox|nox|pre-commit)(?:\s|$)", re.MULTILINE)
_VERSION = re.compile(r"^3\.\d+")


@dataclass
class Case:
    id: int
    repo: str              # owner/name
    sha_fail: str
    sha_success: str
    difficulty: int
    workflow_name: str
    workflow: str          # workflow file text
    log: str               # failing step log(s)
    step_file: str         # e.g. "check_code_quality/5_Check quality.txt"
    gold_diff: str
    changed_files: list[str] = field(default_factory=list)
    commit_link: str = ""


def download(path: Path = DATA) -> Path:
    """Fetch the ~1.5 MB parquet file (public, no account needed)."""
    import httpx

    path.parent.mkdir(parents=True, exist_ok=True)
    resp = httpx.get(URL, timeout=120, follow_redirects=True)
    resp.raise_for_status()
    path.write_bytes(resp.content)
    return path


def load(path: Path = DATA) -> list[Case]:
    import pyarrow.parquet as pq  # optional dependency: pip install -e ".[bench]"

    cases = []
    for r in pq.read_table(path).to_pylist():
        logs = r["logs"] or []
        cases.append(Case(
            id=int(r["id"]), repo=f"{r['repo_owner']}/{r['repo_name']}", sha_fail=r["sha_fail"],
            sha_success=r["sha_success"], difficulty=int(r["difficulty"]),
            workflow_name=r["workflow_name"] or "", workflow=r["workflow"] or "",
            log="\n".join(s["log"] for s in logs),
            step_file=logs[-1]["step_name"] if logs else "", gold_diff=r["diff"] or "",
            changed_files=list(r["changed_files"] or []), commit_link=r["commit_link"] or ""))
    return sorted(cases, key=lambda c: c.id)


def _step_info(case: Case) -> tuple[str, int, str]:
    """(job id, step number, step name) from a log file name like 'lint/5_Run ruff.txt'."""
    m = _STEP_FILE.match(case.step_file)
    return (m["job"], int(m["num"]), m["name"]) if m else ("", 0, "")


def workflow_setup(case: Case) -> tuple[str | None, str]:
    """Install command and Python version for the failing job, read from the workflow file.

    The dataset keeps only the failing step's log, so the install steps that ran before it
    have to come from the workflow. Lines using ${{ }} expressions are dropped.
    """
    import yaml

    pyver = log_parser.python_version(case.log, default="")
    try:
        wf = yaml.load(case.workflow, Loader=yaml.BaseLoader) or {}  # all scalars as str
    except yaml.YAMLError:
        return None, pyver or "3.11"
    jobs = wf.get("jobs") or {}
    job_id, num, name = _step_info(case)
    job = jobs.get(job_id) or next(
        (j for j in jobs.values() if isinstance(j, dict) and j.get("name") == job_id), None)
    if not isinstance(job, dict):
        job = next((j for j in jobs.values() if isinstance(j, dict)), {})
    steps = [s for s in job.get("steps") or [] if isinstance(s, dict)]
    target = next((i for i, s in enumerate(steps) if s.get("name") == name), None)
    if target is None:  # log files count "Set up job" as step 1
        target = min(max(num - 2, 0), len(steps))
    installs: list[str] = []
    for step in steps[:target]:
        for line in str(step.get("run", "")).splitlines():
            if _INSTALL_LINE.search(line) and "${{" not in line:
                installs.append(line.strip())
        version = str((step.get("with") or {}).get("python-version", ""))
        if not pyver and _VERSION.match(version):
            pyver = _VERSION.match(version).group(0)
    if not pyver:  # matrix version, e.g. python-version: ["3.9", "3.11"]
        matrix = (job.get("strategy") or {}).get("matrix") or {}
        versions = matrix.get("python-version") if isinstance(matrix, dict) else None
        if isinstance(versions, list):
            found = [v for v in map(str, versions) if _VERSION.match(v)]
            pyver = found[-1] if found else ""
    return (" && ".join(installs) or None), pyver or "3.11"


def scope(case: Case) -> str:
    """'' if CI Doctor should attempt the case, else the reason it is out of scope."""
    command = log_parser.failing_command(case.log)
    if not command:
        return "failing step is a `uses:` action"
    if _NEEDS_NETWORK.search(command):
        return "runs tox/nox/pre-commit (needs network at test time)"
    ftype = classifier.classify(log_parser.extract_error_context(case.log))
    if not classifier.should_attempt(ftype):
        return f"failure type '{ftype.value}' is not attempted"
    return ""


def to_job(case: Case) -> FailedJob:
    """A FailedJob as if fetched from GitHub, so `fix`'s pipeline can run on it."""
    _, _, step = _step_info(case)
    return FailedJob(repo=case.repo, run_id=case.id, job_id=0, job_name=case.workflow_name,
                     head_sha=case.sha_fail, branch="", failed_step=step, log=case.log,
                     run_url=case.commit_link)
