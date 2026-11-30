"""Docker sandbox: reproduce a failure and verify a patch. (Week 2)

Rules (see docs/ARCHITECTURE.md): python:<ver>-slim image, --cpus 2 --memory 2g,
timeout, network only during dependency install, never mount host secrets.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class RunResult:
    exit_code: int
    output: str
    seconds: float


def prepare(repo_url: str, sha: str, workdir: str) -> str:
    """TODO: git clone + checkout sha into workdir. Return the repo path."""
    raise NotImplementedError


def reproduce(repo_path: str, command: str, python_version: str = "3.11") -> RunResult:
    """TODO: phase 1 install deps (network on), phase 2 run the command (network off)."""
    raise NotImplementedError


def apply_and_test(repo_path: str, diff: str, command: str, python_version: str = "3.11") -> RunResult:
    """TODO: `git apply` the diff (fail cleanly if it doesn't apply), then rerun the failing
    command AND the full test suite."""
    raise NotImplementedError
