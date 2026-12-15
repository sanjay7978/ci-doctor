"""Trim huge CI logs down to the part that explains the failure."""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass

# GitHub Actions log lines start with an ISO timestamp, e.g. 2026-11-30T06:23:53.3828Z
_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z\s?")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

ERROR_PATTERNS = [
    r"Traceback \(most recent call last\)",
    r"\b\w*Error\b",
    r"\bFAILED\b",
    r"\bERROR\b",
    r"^E\s{2,}",                      # pytest assertion detail lines
    r"error:",
    r"Process completed with exit code [1-9]",
    r"ResolutionImpossible",
    r"Could not find a version",
    r"\d+ failed",
    r"\.{3,}\s*Failed$",              # pre-commit hook result line
    r"^- hook id:",
    r"Found \d+ errors?",            # mypy / ruff summary
    r"would reformat",
    r"^\S+\.py:\d+:\d+: [A-Z]{1,3}\d{2,4}\b",  # ruff/flake8 "path.py:3:8: F401 ..."
]
_ERROR_RE = re.compile("|".join(ERROR_PATTERNS), re.MULTILINE)


def clean_line(line: str) -> str:
    """Strip GitHub timestamps and ANSI color codes."""
    return _ANSI.sub("", _TIMESTAMP.sub("", line)).rstrip()


_STEP_START = re.compile(r"^##\[group\]Run ")
_STEP_FAILED = re.compile(r"^##\[error\]Process completed with exit code [1-9]")
_CLEANUP = re.compile(r"^Post job cleanup\.")


def failed_step_lines(lines: list[str]) -> list[str]:
    """Narrow cleaned log lines to the step that failed.

    GitHub starts each step with ``##[group]Run <cmd>`` and ends a failed one with
    ``##[error]Process completed with exit code N``. Everything after
    ``Post job cleanup.`` is runner noise. Falls back to the whole log (minus the
    cleanup) when the markers are missing, e.g. for saved local logs.
    """
    end = next((i for i, line in enumerate(lines) if _CLEANUP.match(line)), len(lines))
    lines = lines[:end]
    err = next((i for i, line in enumerate(lines) if _STEP_FAILED.match(line)), None)
    if err is None:
        return lines
    start = next((i for i in range(err, -1, -1) if _STEP_START.match(lines[i])), 0)
    return lines[start : err + 1]


@dataclass
class Step:
    """A `run:` or `uses:` step as it appears in a GitHub Actions log."""

    header: str           # text after "##[group]Run "
    script: str           # the full shell script ("" for `uses:` actions)
    failed: bool = False

    @property
    def is_action(self) -> bool:
        return bool(_ACTION.match(self.header))


_ACTION = re.compile(r"^[\w.-]+/[\w./-]+@\S+$")
_INSTALL = re.compile(r"\b(pip|pip3|uv pip|poetry|pipenv)\s+(install|sync)\b|\buv sync\b")


def parse_steps(log: str) -> list[Step]:
    """All `Run` steps of a job log, in order, with the failed one marked."""
    lines = [clean_line(line) for line in log.splitlines()]
    end = next((i for i, line in enumerate(lines) if _CLEANUP.match(line)), len(lines))
    steps: list[Step] = []
    i = 0
    while i < end:
        if _STEP_START.match(lines[i]):
            header = lines[i][len("##[group]Run "):].strip()
            script: list[str] = []
            j = i + 1
            while j < end and not lines[j].startswith(("shell:", "##[endgroup]", "with:")):
                script.append(lines[j])
                j += 1
            is_shell = j < end and lines[j].startswith("shell:")
            steps.append(Step(header, "\n".join(script).strip() if is_shell else ""))
        elif _STEP_FAILED.match(lines[i]) and steps and not any(st.failed for st in steps):
            steps[-1].failed = True
        i += 1
    return steps


def failing_command(log: str) -> str:
    """The shell script of the step that failed ("" if it was a `uses:` action)."""
    failed = next((st for st in parse_steps(log) if st.failed), None)
    return failed.script if failed else ""


def install_commands(log: str) -> list[str]:
    """Dependency-install scripts that ran up to and including the failed step."""
    out: list[str] = []
    for st in parse_steps(log):
        if st.script and _INSTALL.search(st.script):
            out.append(st.script)
        if st.failed:
            break
    return out


def python_version(log: str, default: str = "3.11") -> str:
    """Python version used by setup-python, e.g. "3.11"."""
    text = "\n".join(clean_line(line) for line in log.splitlines()[:3000])
    m = re.search(r"Successfully set up CPython \((\d+\.\d+)", text) or re.search(
        r"python-version:\s*['\"]?(\d+\.\d+)", text)
    return m.group(1) if m else default


def extract_error_context(
    log: str, before: int = 5, after: int = 15, max_chars: int = 12_000
) -> str:
    """Keep only the windows of lines around error markers.

    Overlapping windows are merged. Only the failed step is searched, and its tail (where the summary
    usually is) is always kept. The result is capped at roughly ``max_chars`` (~3k tokens).
    """
    lines = failed_step_lines([clean_line(line) for line in log.splitlines()])
    if not lines:
        return ""

    keep: set[int] = {0} if _STEP_START.match(lines[0]) else set()  # the failing command
    for i, line in enumerate(lines):
        if _ERROR_RE.search(line):
            keep.update(range(max(0, i - before), min(len(lines), i + after + 1)))
    keep.update(range(max(0, len(lines) - 20), len(lines)))  # always keep the tail

    out: list[str] = []
    prev = -1
    for i in sorted(keep):
        if i != prev + 1:
            out.append("...")
        out.append(lines[i])
        prev = i
    text = "\n".join(out).strip()

    if len(text) > max_chars:  # keep head (first error) + tail (summary)
        half = max_chars // 2
        text = text[:half] + "\n...[trimmed]...\n" + text[-half:]
    return text


_PYTEST_E = re.compile(r"^E\s+([\w.]+(?:Error|Exception|Exit|Warning|URL|Invalid\w*)):\s*(.+)")
_EXC = re.compile(r"\b([\w.]*\w(?:Error|Exception)):\s*(.+)")
_HOOK = re.compile(r"^- hook id:\s*(\S+)")
_PYTEST_FAILED = re.compile(r"^FAILED (\S+)")
_PIP = re.compile(r"^ERROR: (Cannot install .+?)(?: because .*)?$"
                  r"|^ERROR: (Could not find a version .+|No matching distribution .+)")
_LINT_CODE = re.compile(r"^\S+\.py:\d+:\d+: ([A-Z]{1,3}\d{2,4})\b")
_FORMATTERS = (  # formatter checks print a diff or file list, not an error line
    ("isort", re.compile(r"Imports are incorrectly sorted")),
    ("black", re.compile(r"^would reformat |Oh no! .* would be reformatted")),
    ("ruff format", re.compile(r"^Would reformat: |files? would be reformatted")),
    ("diff", re.compile(r"^\+\+\+ \S*reformatted/|\(reformatted\)$")),
)
_SUMMARY = re.compile(r"(\d+ failed.*?)\s*=*$|(Found \d+ errors?.*)")


def _normalize(sig: str) -> str:
    sig = re.sub(r"\s*\((?:from )?/[^)]*\)", "", sig)  # drop "(/abs/path/to/module.py)"
    sig = re.sub(r"0x[0-9a-f]+|(?<![\w.])/[^\s'\"]+", "<x>", sig)  # drop addresses/abs paths
    return sig.strip()[:200]


def error_signature(text: str) -> str:
    """A short fingerprint of the main error, used to confirm reproduction.

    Tried in order: a pytest ``E   pkg.SomeError: msg`` line, any
    ``SomeError: msg`` line (last one wins: the innermost traceback frame),
    a pip resolver error, a failed pre-commit hook, the first ``FAILED test::id``, ruff/flake8 rule
    codes, a formatter check (isort/black/ruff format/yapf diff), then a summary
    like "1 failed, 10 passed" or "Found 2 errors".
    Example: "ModuleNotFoundError: No module named 'foo'".
    """
    lines = text.splitlines()
    for regex in (_PYTEST_E, _EXC):
        for line in reversed(lines):
            m = regex.search(line)
            if m:
                return _normalize(f"{m.group(1)}: {m.group(2)}")
    for line in lines:
        m = _PIP.match(line)
        if m:
            return _normalize(m.group(1) or m.group(2))
    hooks = [m.group(1) for prev, line in itertools.pairwise(lines)
             if prev.endswith("Failed") and (m := _HOOK.match(line))]
    if hooks:
        return _normalize("pre-commit hook failed: " + ", ".join(dict.fromkeys(hooks)))
    for line in lines:
        m = _PYTEST_FAILED.match(line)
        if m:
            return _normalize(f"FAILED {m.group(1)}")
    codes = sorted({m.group(1) for line in lines if (m := _LINT_CODE.match(line))})
    if codes:
        return _normalize("lint: " + ", ".join(codes))
    for name, regex in _FORMATTERS:
        if any(regex.search(line) for line in lines):
            return f"format: {name}"
    for line in reversed(lines):
        m = _SUMMARY.search(line)
        if m:
            return _normalize(m.group(1) or m.group(2))
    return ""


def signatures_match(expected: str, actual: str) -> bool:
    """Did the sandbox reproduce the CI failure? Signatures are already normalized."""
    if not expected or not actual:
        return False
    return expected == actual or expected in actual or actual in expected
