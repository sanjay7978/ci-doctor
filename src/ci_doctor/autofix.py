"""Turn a failing lint/format *check* command into the tool's own *fix* command.

Formatting failures (unsorted imports, "would reformat") are exact, mechanical edits that
an LLM rarely reproduces character for character. The tool that reported them can fix
them itself, so the agent runs that first (in the sandbox, network off), verifies the
result like any other patch, and only falls back to the LLM if errors remain.
"""

from __future__ import annotations

import re
import shlex

_PREFIX = re.compile(r"^(?:python3? -m |poetry run |pipenv run )?")
_SPLIT = re.compile(r"\s*(?:&&|;|\n)\s*")


def _drop(args: list[str], flags: set[str]) -> list[str]:
    return [a for a in args if a not in flags]


def _fix_segment(segment: str) -> str | None:
    prefix = _PREFIX.match(segment).group(0)
    try:
        words = shlex.split(segment[len(prefix):])
    except ValueError:
        return None
    if not words:
        return None
    tool, args = words[0], words[1:]
    if tool == "ruff":
        if args[:1] == ["format"]:
            fixed = ["ruff", "format", *_drop(args[1:], {"--check", "--diff"})]
        elif args[:1] == ["check"]:
            fixed = ["ruff", "check", "--fix", *_drop(args[1:], {"--fix", "--no-fix"})]
        else:  # old syntax: `ruff .`
            fixed = ["ruff", "--fix", *_drop(args, {"--fix", "--no-fix"})]
    elif tool == "black":
        fixed = ["black", *_drop(args, {"--check", "--diff"})]
    elif tool == "isort":
        fixed = ["isort", *_drop(args, {"--check-only", "--check", "-c", "--diff"})]
    elif tool == "yapf":
        rest = _drop(args, {"--diff", "-d", "--in-place", "-i"})
        fixed = ["yapf", "--in-place", *rest]
    else:  # flake8, pylint, mypy, pytest, ...: no mechanical fix
        return None
    return prefix + shlex.join(fixed)


def fix_command(command: str) -> str | None:
    """Shell command that applies the formatters' own fixes, or None if none apply.

    Every fixer runs even if an earlier one fails (`;`), and the whole thing exits 0:
    whether the result is good is decided by re-running the original check.
    """
    fixes = [f for seg in _SPLIT.split(command.strip()) if seg and (f := _fix_segment(seg))]
    return "; ".join(fixes) + "; true" if fixes else None
