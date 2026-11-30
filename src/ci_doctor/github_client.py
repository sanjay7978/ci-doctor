"""GitHub access: failed runs, job logs, PRs and comments. (Week 1 / Week 3)"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass

import httpx

from .config import settings

API = "https://api.github.com"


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


def _get(client: httpx.Client, path: str, **params: object) -> httpx.Response:
    resp = client.get(path, params=params or None)
    if not resp.is_success:
        try:
            msg = resp.json().get("message", resp.text)
        except ValueError:
            msg = resp.text
        raise GitHubError(f"GitHub API {resp.status_code} for {path}: {msg}")
    return resp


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
    return FailedJob(
        repo=repo,
        run_id=run_id,
        job_id=job["id"],
        job_name=job["name"],
        head_sha=run.get("head_sha", ""),
        branch=run.get("head_branch", ""),
        failed_step=step,
        log=log,
    )


def open_fix_pr(repo: str, base_branch: str, diff: str, title: str, body: str) -> str:
    """TODO: create branch ci-doctor/fix-<sha>, commit the patch, open a PR. Return the PR URL.
    Never enable auto-merge."""
    raise NotImplementedError


def comment(repo: str, sha: str, body: str) -> None:
    """TODO: comment on the commit/PR with a diagnosis when no fix was found."""
    raise NotImplementedError
