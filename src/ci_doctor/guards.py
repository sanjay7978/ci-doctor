"""Detect patches that 'fix' CI by tampering with tests instead of fixing code."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

TEST_FILE = re.compile(r"(^|/)(tests?/|test_[^/]*\.py$|[^/]*_test\.py$|conftest\.py$)")

SUSPICIOUS_ADDED = [
    (re.compile(r"@pytest\.mark\.(skip|skipif|xfail)"), "adds a pytest skip/xfail marker"),
    (re.compile(r"pytest\.skip\("), "calls pytest.skip()"),
    (re.compile(r"@unittest\.skip"), "adds a unittest skip"),
    (re.compile(r"assert\s+True\b"), "adds 'assert True'"),
    (re.compile(r"continue-on-error:\s*true"), "makes the CI step ignore failures"),
    (re.compile(r"\|\|\s*true\b"), "appends '|| true' to a command"),
    (re.compile(r"--deselect|-k\s+['\"]?not\s"), "deselects tests on the command line"),
]


@dataclass
class GuardResult:
    ok: bool
    reasons: list[str] = field(default_factory=list)


def _files_in_diff(diff: str) -> list[tuple[str, list[str], list[str]]]:
    """Split a unified diff into (path, added_lines, removed_lines)."""
    files: list[tuple[str, list[str], list[str]]] = []
    path, added, removed = None, [], []
    for line in diff.splitlines():
        if line.startswith("+++ "):
            if path is not None:
                files.append((path, added, removed))
            path = line[4:].removeprefix("b/").strip()
            added, removed = [], []
        elif line.startswith("--- "):
            continue
        elif line.startswith("+"):
            added.append(line[1:])
        elif line.startswith("-"):
            removed.append(line[1:])
    if path is not None:
        files.append((path, added, removed))
    return files


def check_patch(diff: str) -> GuardResult:
    """Return ok=False with reasons if the patch looks like test tampering."""
    reasons: list[str] = []
    for path, added, removed in _files_in_diff(diff):
        if path == "/dev/null":
            continue
        is_test = bool(TEST_FILE.search(path))
        is_workflow = path.startswith(".github/workflows/")

        for line in added:
            for pattern, why in SUSPICIOUS_ADDED:
                if pattern.search(line) and (is_test or is_workflow or "skip" not in why):
                    reasons.append(f"{path}: {why}")

        if is_test:
            removed_tests = sum(1 for line in removed if re.match(r"\s*def test_", line))
            added_tests = sum(1 for line in added if re.match(r"\s*def test_", line))
            if removed_tests > added_tests:
                reasons.append(f"{path}: removes {removed_tests - added_tests} test function(s)")
            removed_asserts = sum(1 for line in removed if line.strip().startswith("assert"))
            added_asserts = sum(1 for line in added if line.strip().startswith("assert"))
            if removed_asserts > added_asserts:
                reasons.append(f"{path}: removes {removed_asserts - added_asserts} assertion(s)")

    return GuardResult(ok=not reasons, reasons=sorted(set(reasons)))
