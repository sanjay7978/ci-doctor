"""GitHub access: failed runs, job logs, PRs and comments."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import httpx

from .config import settings

API = "https://api.github.com"
BRANCH_PREFIX = "ci-doctor/"


class GitHubError(RuntimeError):
    """Raised when the GitHub API returns an error or unexpected data."""


@dataclass
class FailedJob:
    repo: str          # "owner/name"
    run_id: int
    job_id: int
    job_name: str
    head_sha: str
    branch: str
    failed_step: str   # name of the failing step
    log: str           # raw log text
    pull_number: int | None = None  # first PR of the run, if any
    run_url: str = ""  # html_url of the run


def _token() -> str:
    """GITHUB_TOKEN, else `gh auth token` (dev convenience), else ""."""
    if settings.github_token:
        return settings.github_token
    try:
        out = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=10, check=False)
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    token = _token()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.Client(
        base_url=API, headers=headers, timeout=30, follow_redirects=True, transport=transport
    )


def _check(resp: httpx.Response, path: str) -> httpx.Response:
    if not resp.is_success:
        try:
            msg = resp.json().get("message", resp.text)
        except (ValueError, AttributeError):
            msg = resp.text
        raise GitHubError(f"GitHub API {resp.status_code} for {path}: {msg}")
    return resp


def _get(client: httpx.Client, path: str, **params: object) -> httpx.Response:
    return _check(client.get(path, params=params or None), path)


def _send(client: httpx.Client, method: str, path: str, payload: dict) -> httpx.Response:
    return _check(client.request(method, path, json=payload), path)


def list_failed_runs(
    repo: str, limit: int = 10, transport: httpx.BaseTransport | None = None
) -> list[dict]:
    """Recent failed workflow runs, newest first."""
    with _client(transport) as c:
        data = _get(c, f"/repos/{repo}/actions/runs", status="failure", per_page=limit).json()
    keys = ("id", "name", "head_sha", "head_branch", "event", "created_at", "html_url")
    return [{k: r.get(k) for k in keys} for r in data.get("workflow_runs", [])]


def get_failed_job(
    repo: str, run_id: int, transport: httpx.BaseTransport | None = None
) -> FailedJob:
    """First failed job of a run, with its failing step and raw log."""
    if not _token():
        raise GitHubError("Downloading job logs needs a token: set GITHUB_TOKEN in .env.")
    with _client(transport) as c:
        run = _get(c, f"/repos/{repo}/actions/runs/{run_id}").json()
        jobs = _get(c, f"/repos/{repo}/actions/runs/{run_id}/jobs", filter="latest", per_page=100)
        job = next((j for j in jobs.json().get("jobs", []) if j.get("conclusion") == "failure"), None)
        if job is None:
            raise GitHubError(f"No failed job found in run {run_id} of {repo}.")
        step = next(
            (s["name"] for s in job.get("steps", []) if s.get("conclusion") == "failure"), ""
        )
        log = _get(c, f"/repos/{repo}/actions/jobs/{job['id']}/logs").text
    prs = run.get("pull_requests") or []
    return FailedJob(
        repo=repo,
        run_id=run_id,
        job_id=job["id"],
        job_name=job["name"],
        head_sha=run.get("head_sha", ""),
        branch=run.get("head_branch", ""),
        failed_step=step,
        log=log,
        pull_number=prs[0].get("number") if prs else None,
        run_url=run.get("html_url", ""),
    )


def _skip_change(path: str) -> bool:
    parts = path.split("/")
    return "__pycache__" in parts or any(p.endswith(".egg-info") for p in parts)


def read_changes(repo_path: str) -> dict[str, str | None]:
    """Working-tree changes vs HEAD: path -> new text, or None if deleted."""
    out = subprocess.run(
        ["git", "status", "--porcelain=v1", "-z", "-uall"],
        cwd=repo_path, capture_output=True, text=True, check=True,
    ).stdout
    entries = out.split("\0")
    changes: dict[str, str | None] = {}
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        status, path = entry[:2], entry[3:]
        if "R" in status or "C" in status:  # next entry is the original path
            old = entries[i]
            i += 1
            if "R" in status and not _skip_change(old):
                changes[old] = None
        if _skip_change(path):
            continue
        full = Path(repo_path) / path
        if full.is_file():
            changes[path] = full.read_bytes().decode("utf-8", errors="replace")
        else:
            changes[path] = None
    return changes


_DIFF_FILE = re.compile(r"^diff --git a/(.+?) b/(.+)$", re.MULTILINE)


def file_modes(repo_path: str, diff: str) -> dict[str, str]:
    """Git file mode (100644 / 100755) of each file the diff touches, as it is on disk."""
    modes = {}
    for _, path in _DIFF_FILE.findall(diff):
        full = Path(repo_path) / path
        if full.is_file():
            modes[path] = "100755" if os.access(full, os.X_OK) else "100644"
    return modes


def open_fix_pr(
    repo: str,
    base_branch: str,
    head_sha: str,
    files: dict[str, str | None],
    title: str,
    body: str,
    branch: str,
    transport: httpx.BaseTransport | None = None,
    modes: dict[str, str] | None = None,
) -> str:
    """Commit `files` on top of head_sha via the Git Data API and open a PR. Never merges."""
    owner = repo.split("/")[0]
    with _client(transport) as c:
        base_tree = _get(c, f"/repos/{repo}/git/commits/{head_sha}").json()["tree"]["sha"]
        entries: list[dict] = []
        for path, text in files.items():
            sha: str | None = None
            if text is not None:
                blob = _send(c, "POST", f"/repos/{repo}/git/blobs",
                             {"content": text, "encoding": "utf-8"})
                sha = blob.json()["sha"]
            entries.append({"path": path, "mode": (modes or {}).get(path, "100644"),
                            "type": "blob", "sha": sha})
        tree = _send(c, "POST", f"/repos/{repo}/git/trees",
                     {"base_tree": base_tree, "tree": entries}).json()["sha"]
        commit = _send(c, "POST", f"/repos/{repo}/git/commits",
                       {"message": title, "tree": tree, "parents": [head_sha]}).json()["sha"]
        ref_path = f"/repos/{repo}/git/refs"
        resp = c.post(ref_path, json={"ref": f"refs/heads/{branch}", "sha": commit})
        if resp.status_code == 422 and "already exists" in resp.text:
            existing = _get(c, f"/repos/{repo}/pulls", head=f"{owner}:{branch}", state="open").json()
            if existing:
                return existing[0]["html_url"]
            _send(c, "PATCH", f"{ref_path}/heads/{branch}", {"sha": commit, "force": True})
        else:
            _check(resp, ref_path)
        pr = _send(c, "POST", f"/repos/{repo}/pulls", {
            "title": title, "body": body, "head": branch, "base": base_branch,
            "maintainer_can_modify": True,
        })
        return pr.json()["html_url"]


def comment(
    repo: str,
    body: str,
    *,
    sha: str = "",
    pull_number: int | None = None,
    transport: httpx.BaseTransport | None = None,
) -> str:
    """Comment on the PR (if given) else the commit. Returns the comment URL."""
    if pull_number:
        path = f"/repos/{repo}/issues/{pull_number}/comments"
    elif sha:
        path = f"/repos/{repo}/commits/{sha}/comments"
    else:
        raise GitHubError("comment() needs a pull_number or a commit sha.")
    with _client(transport) as c:
        return _send(c, "POST", path, {"body": body}).json()["html_url"]
