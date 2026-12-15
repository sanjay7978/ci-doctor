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
    commit_date: str = ""   # ISO time of the failing commit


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
            changed_files=list(r["changed_files"] or []), commit_link=r["commit_link"] or "",
            commit_date=r.get("commit_date") or ""))
    return sorted(cases, key=lambda c: c.id)


def _step_info(case: Case) -> tuple[str, int, str]:
    """(job id, step number, step name) from a log file name like 'lint/5_Run ruff.txt'."""
    m = _STEP_FILE.match(case.step_file)
    return (m["job"], int(m["num"]), m["name"]) if m else ("", 0, "")


_EXPR = re.compile(r"\$\{\{\s*([^}]*?)\s*\}\}")
_PIP = re.compile(r"(?<![\w-])(?:python3? -m pip|pip3?)\s+install\b")
_PIP_ONLY_FLAGS = re.compile(
    r"\s(?:--progress-bar\s+\S+|--no-input|--disable-pip-version-check|--use-pep517)")


def _find_job(jobs: dict, job_label: str) -> tuple[dict, dict[str, str]]:
    """The job a log label like 'run-tests (3.8, full, pinned)' names, and its matrix values."""
    m = re.match(r"^(.*?)\s*\((.*)\)$", job_label)
    base, values = (m[1], [v.strip() for v in m[2].split(",")]) if m else (job_label, [])
    found = jobs.get(base) or next((j for j in jobs.values() if isinstance(j, dict)
                                    and j.get("name") == base), None)
    combo: dict[str, str] = {}
    if not isinstance(found, dict):  # name template, e.g. "Python ${{ matrix.python-version }}"
        for job in (j for j in jobs.values() if isinstance(j, dict)):
            template = str(job.get("name") or "")
            if "${{" not in template:
                continue
            pattern, names = "", []
            for part in re.split(r"(\$\{\{[^}]*\}\})", template):
                key = re.match(r"\$\{\{\s*matrix\.([\w-]+)\s*\}\}", part)
                if key:
                    names.append(key[1])
                    pattern += f"(?P<g{len(names)}>.+?)"
                else:
                    pattern += re.escape(part)
            if hit := re.fullmatch(pattern, job_label):
                found = job
                combo = {n: hit[f"g{i}"] for i, n in enumerate(names, 1)}
                break
    if not isinstance(found, dict):
        found = next((j for j in jobs.values() if isinstance(j, dict)), {})
    matrix = (found.get("strategy") or {}).get("matrix") or {}
    keys = [k for k in matrix if k not in ("include", "exclude")] if isinstance(matrix, dict) else []
    combo = {**dict(zip(keys, values, strict=False)), **combo}
    for key in keys:  # no label values (single job): take each key's first value
        if key not in combo and isinstance(matrix[key], list) and matrix[key]:
            combo[key] = str(matrix[key][0])
    return found, combo


def _substitute(text: str, combo: dict[str, str]) -> str:
    """Fill ${{ matrix.x }} from the job's matrix values; other expressions become ''."""
    def repl(m: re.Match) -> str:
        expr = m[1].replace(" ", "")
        return combo.get(expr[len("matrix."):], "") if expr.startswith("matrix.") else ""
    return _EXPR.sub(repl, text)


def workflow_setup(case: Case) -> tuple[str | None, str]:
    """Install script and Python version for the failing job, read from the workflow file.

    The dataset keeps only the failing step's log, so the install steps that ran before it
    have to come from the workflow: every earlier `run:` step that installs packages, with
    ${{ matrix.* }} filled in from the job's label.
    """
    import yaml

    pyver = log_parser.python_version(case.log, default="")
    try:
        wf = yaml.load(case.workflow, Loader=yaml.BaseLoader) or {}  # all scalars as str
    except yaml.YAMLError:
        return None, pyver or "3.11"
    job_label, num, name = _step_info(case)
    job, combo = _find_job(wf.get("jobs") or {}, job_label)
    steps = [s for s in job.get("steps") or [] if isinstance(s, dict)]
    target = next((i for i, s in enumerate(steps) if s.get("name") == name), None)
    if target is None:  # log files count "Set up job" as step 1
        target = min(max(num - 2, 0), len(steps))
    scripts: list[str] = []
    for step in steps[:target]:
        run = _substitute(str(step.get("run", "")), combo).strip()
        if run and log_parser._INSTALL.search(run):
            scripts.append(run)
        version = _substitute(str((step.get("with") or {}).get("python-version", "")), combo)
        if not pyver and _VERSION.match(version.strip()):
            pyver = _VERSION.match(version.strip()).group(0)
    return ("\n".join(scripts) or None), pyver or "3.11"


def pin_to_date(install_cmd: str, date: str) -> str:
    """Install packages as they were on `date` (uv --exclude-newer), falling back to pip.

    Old cases break today because unpinned tools moved on (e.g. ruff dropped `ruff <path>`).
    """
    if not date:
        return install_cmd
    pinned = _PIP_ONLY_FLAGS.sub("", _PIP.sub("uv pip install --system", install_cmd))
    return (f"(pip install -q uv && export UV_EXCLUDE_NEWER={date} && set -e\n{pinned}\n)"
            f" || (set -e\n{install_cmd}\n)")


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
