"""PR body and comment text (pure functions, no I/O)."""

from __future__ import annotations

import re

MAX_DIFF_LINES = 300
MAX_EXCERPT_LINES = 60
FOOTER = "_Please review before merging. CI Doctor never merges automatically._"


def _fence(text: str, lang: str = "") -> str:
    """Fenced block using a fence longer than any backtick run inside `text`."""
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}{lang}\n{text}\n{ticks}"


def _truncate(text: str, max_lines: int, keep: str = "head") -> tuple[str, int]:
    lines = text.splitlines()
    if len(lines) <= max_lines:
        return text.rstrip("\n"), 0
    cut = len(lines) - max_lines
    kept = lines[:max_lines] if keep == "head" else lines[-max_lines:]
    return "\n".join(kept), cut


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def pr_title(failure_type: str, explanation: str) -> str:
    prefix = "CI Doctor: "
    first = re.split(r"(?<=[.!?])\s|\n", explanation.strip(), maxsplit=1)[0].strip().rstrip(".")
    if not first:
        return f"{prefix}fix {failure_type} failure"
    room = 72 - len(prefix)
    if len(first) > room:
        first = first[: room - 3].rstrip() + "..."
    return prefix + first


def _changed_files(diff: str) -> list[str]:
    files = re.findall(r"^\+\+\+ b/(.+?)\s*$", diff, flags=re.MULTILINE)
    return list(dict.fromkeys(files))


def pr_body(
    *,
    explanation: str,
    failure_type: str,
    attempts: int,
    model: str,
    run_url: str,
    command: str,
    verification: str,
    diff: str,
    prompt_tokens: int,
    completion_tokens: int,
    cheat_rejections: int,
) -> str:
    parts = ["## CI Doctor fix", "", "### Cause", explanation.strip(), "", "### What changed"]
    files = _changed_files(diff)
    parts += [f"- `{f}`" for f in files] or ["- (see diff)"]
    parts += ["", "### Verification", verification.strip()]
    if command:
        parts += ["", "Sandbox command:", "", _fence(command, "sh")]
    parts += [
        "",
        (
            f"**Failure type:** `{failure_type}` | **Attempts:** {attempts}"
            f" | **Model:** {model or 'n/a'}"
            f" | **Tokens:** {prompt_tokens} prompt + {completion_tokens} completion"
            f" | **Tampering rejections:** {cheat_rejections}"
        ),
    ]
    if run_url:
        parts += ["", f"Failed run: {run_url}"]
    shown, cut = _truncate(diff, MAX_DIFF_LINES)
    parts += ["", "<details>", "<summary>Diff</summary>", "", _fence(shown, "diff")]
    if cut:
        parts += ["", f"_Diff truncated: {cut} more lines not shown._"]
    parts += ["", "</details>", "", "---", FOOTER]
    return "\n".join(parts)


def diagnosis_comment(
    *,
    failure_type: str,
    signature: str,
    error_excerpt: str,
    attempts: list[tuple[int, str, str]],
    reason: str,
    run_url: str,
    model: str,
) -> str:
    parts = [
        "## CI Doctor diagnosis",
        "",
        f"**{reason}**",
        "",
        f"- Failure type: `{failure_type}`",
        f"- Signature: `{signature}`",
    ]
    if model:
        parts.append(f"- Model: {model}")
    if run_url:
        parts.append(f"- Failed run: {run_url}")
    shown, cut = _truncate(error_excerpt, MAX_EXCERPT_LINES, keep="tail")
    parts += ["", "### Error"]
    if cut:
        parts.append(f"_(first {cut} lines omitted)_")
    parts.append(_fence(shown))
    if attempts:
        parts += ["", "### Attempts", "", "| # | Outcome | Explanation |", "|---|---|---|"]
        parts += [f"| {n} | {_cell(outcome)} | {_cell(expl)} |" for n, outcome, expl in attempts]
    parts += [
        "",
        "---",
        "_Automated by CI Doctor. Nothing was changed in this repository._",
    ]
    return "\n".join(parts)
