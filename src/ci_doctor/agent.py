"""The repair loop: reproduce -> patch -> guard -> verify -> retry.

The LLM answers with SEARCH/REPLACE edit blocks (small models write these far more
reliably than unified diffs). We apply them to the working tree and let git produce
the unified diff, which is what the guards check and the sandbox applies.
"""

from __future__ import annotations

import logging
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import autofix, guards, log_parser, sandbox
from .llm import LLM

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a CI repair agent. You get a failing CI step (its command and trimmed
log), the repository's file list, the last commit, and the relevant source files.
Find the real cause and produce the SMALLEST change that makes the step pass.

Reply in exactly this format:

EXPLANATION: <one sentence: the root cause and the fix>

FILE: <path relative to the repo root>
<<<<<<< SEARCH
<lines copied exactly from the current file>
=======
<replacement lines>
>>>>>>> REPLACE

Rules:
- SEARCH must match the current file exactly, including indentation, and be unique in it.
- Fix EVERY error the log reports (e.g. all lint findings), not just the first one.
- Use one block per change; several blocks (and files) are fine. Keep the change minimal.
- To create a new file, leave the SEARCH section empty.
- Fix the code or the dependency pins, never the tests: do not delete, skip or weaken
  tests, and never make CI ignore failures."""

MAX_FILE_LINES = 400
MAX_CONTEXT_CHARS = 40_000
MAX_COMMIT_CHARS = 6_000
DEPENDENCY_FILES = ("requirements.txt", "requirements-dev.txt", "pyproject.toml", "setup.py",
                    "setup.cfg", "constraints.txt")

_FILE = re.compile(r"^FILE:\s*`?([^\s`]+)`?\s*$", re.MULTILINE)
_BLOCK = re.compile(
    r"^<{5,9} SEARCH\n(?P<search>.*?)\n?^={5,9}\n(?P<replace>.*?)\n?^>{5,9} REPLACE",
    re.DOTALL | re.MULTILINE,
)
_MARKER = re.compile(r"^(<{5,9} SEARCH|={5,9}|>{5,9} REPLACE)$", re.MULTILINE)
_PATH = re.compile(r"[\w./-]+\.(?:py|txt|toml|cfg|ini|ya?ml)\b")
_IMPORT = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))", re.MULTILINE)


@dataclass
class Edit:
    path: str
    search: str
    replace: str


class EditError(ValueError):
    """The LLM's edits can't be applied (bad path, SEARCH not found, ...)."""


@dataclass
class Attempt:
    number: int
    outcome: str          # "fixed" | "failed" | "rejected" | "bad_edit" | "no_edit"
    explanation: str = ""
    diff: str = ""
    feedback: str = ""    # what we tell the LLM next time
    prompt_chars: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    llm_seconds: float = 0.0
    test_seconds: float = 0.0


@dataclass
class RepairResult:
    fixed: bool
    attempts: int
    diff: str = ""
    explanation: str = ""
    cheat_rejections: int = 0
    history: list[Attempt] = field(default_factory=list)
    image: str = ""       # sandbox env image in use at the end (caller cleans it up)
    model: str = ""
    autofix: bool = False  # fixed by the formatters' own fix command, no LLM

    @property
    def prompt_tokens(self) -> int:
        return sum(a.prompt_tokens for a in self.history)

    @property
    def completion_tokens(self) -> int:
        return sum(a.completion_tokens for a in self.history)


# ---------------------------------------------------------------- parsing + edits

def parse_response(text: str) -> tuple[str, list[Edit]]:
    """Pull the EXPLANATION line and the SEARCH/REPLACE blocks out of an LLM reply."""
    m = re.search(r"EXPLANATION:\s*(.+)", text)
    explanation = m.group(1).strip() if m else ""
    files = [(m.start(), m.group(1)) for m in _FILE.finditer(text)]
    edits = []
    for b in _BLOCK.finditer(text):  # a block belongs to the nearest FILE: line above it
        path = next((f for pos, f in reversed(files) if pos < b.start()), None)
        if path:
            edits.append(Edit(path, b["search"], b["replace"]))
    return explanation, edits


def _safe_path(repo: Path, rel: str) -> Path:
    rel = rel.removeprefix("./").removeprefix("a/").removeprefix("b/")
    target = (repo / rel).resolve()
    if not target.is_relative_to(repo.resolve()) or ".git" in Path(rel).parts:
        raise EditError(f"refusing to edit a path outside the repo: {rel}")
    return target


def _replace_once(content: str, search: str, replace: str, path: str) -> str:
    count = content.count(search)
    if count == 1:
        return content.replace(search, replace, 1)
    if count > 1:
        raise EditError(f"SEARCH block matches {count} places in {path}; include more lines")
    # tolerate trailing-whitespace differences, matching whole lines
    lines, want = content.splitlines(keepends=True), search.splitlines()
    stripped = [line.rstrip() for line in lines]
    want_stripped = [w.rstrip() for w in want]
    hits = [i for i in range(len(lines) - len(want) + 1)
            if stripped[i : i + len(want)] == want_stripped]
    if len(hits) != 1:
        raise EditError(f"SEARCH block not found in {path} (copy the lines exactly)")
    i = hits[0]
    new = replace if not replace or replace.endswith("\n") else replace + "\n"
    return "".join(lines[:i]) + new + "".join(lines[i + len(want):])


def edits_to_diff(repo_path: str, edits: list[Edit]) -> str:
    """Apply edits to the working tree, return `git diff`, then restore the tree."""
    repo = Path(repo_path)
    try:
        for e in edits:
            if _MARKER.search(e.replace):
                raise EditError(f"malformed block for {e.path}: REPLACE contains edit markers")
            target = _safe_path(repo, e.path)
            if not e.search.strip():
                if target.exists() and target.read_text().strip():
                    raise EditError(f"empty SEARCH is only for new files, but {e.path} exists")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(e.replace if e.replace.endswith("\n") else e.replace + "\n")
                _git(repo_path, "add", "-N", str(target.relative_to(repo.resolve())))
                continue
            if not target.exists():
                raise EditError(f"{e.path} does not exist")
            target.write_text(_replace_once(target.read_text(), e.search, e.replace, e.path))
        return _git(repo_path, "diff")
    finally:
        _git(repo_path, "reset", "-q")  # drop intent-to-add entries before the hard reset
        sandbox.reset(repo_path)


# ---------------------------------------------------------------- context

def _git(repo_path: str, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=repo_path, capture_output=True, text=True, check=False)
    return out.stdout


def _tracked_files(repo_path: str) -> list[str]:
    return _git(repo_path, "ls-files").splitlines()


def relevant_files(repo_path: str, error_text: str, failure_type: str = "") -> list[str]:
    """Files named in the error (matched by path suffix), dependency manifests for
    dependency/import failures, and repo modules imported by those files."""
    tracked = _tracked_files(repo_path)
    picked: list[str] = []

    def add(path: str) -> None:
        if path in tracked and path not in picked:
            picked.append(path)

    for mention in _PATH.findall(error_text):
        mention = mention.lstrip("./")
        for path in tracked:
            if mention == path or mention.endswith("/" + path):
                add(path)
    if failure_type in ("dependency", "import") or not picked:
        for name in DEPENDENCY_FILES:
            add(name)
    # one level of local imports (pytest often names only the test); picked grows in the loop
    for path in list(picked):  # noqa: PERF101
        if not path.endswith(".py"):
            continue
        source = (Path(repo_path) / path).read_text(errors="ignore")
        for m in _IMPORT.finditer(source):
            mod = (m.group(1) or m.group(2)).replace(".", "/")
            add(f"{mod}.py")
            add(f"{mod}/__init__.py")
            add(f"src/{mod}.py")
    return picked


def build_prompt(repo_path: str, error_text: str, command: str, failure_type: str,
                 history: list[Attempt]) -> str:
    parts = [f"## Failing step\nFailure type: {failure_type or 'unknown'}\nCommand:\n{command}",
             f"## Trimmed log\n{error_text}"]
    files = _tracked_files(repo_path)
    parts.append("## Repository files\n" + "\n".join(files[:300]))
    commit = _git(repo_path, "show", "--stat", "--patch", "--format=%h %s", "HEAD")
    if len(commit) > MAX_COMMIT_CHARS:
        commit = commit[:MAX_COMMIT_CHARS] + "\n...[truncated]"
    parts.append(f"## Last commit\n{commit}")

    budget = MAX_CONTEXT_CHARS - sum(map(len, parts))
    for path in relevant_files(repo_path, error_text, failure_type):
        lines = (Path(repo_path) / path).read_text(errors="ignore").splitlines()
        body = "\n".join(lines[:MAX_FILE_LINES])
        if len(lines) > MAX_FILE_LINES:
            body += f"\n...[{len(lines) - MAX_FILE_LINES} more lines]"
        block = f"## File: {path}\n```\n{body}\n```"
        if len(block) > budget:
            break
        parts.append(block)
        budget -= len(block)

    for a in history:
        parts.append(
            f"## Previous attempt {a.number} ({a.outcome}) — it was reverted\n"
            f"Explanation: {a.explanation or '-'}\n```diff\n{a.diff or '(no diff)'}\n```\n"
            f"Result:\n{a.feedback}")
    if history:
        parts.append("Write a NEW complete fix against the original files shown above. If a "
                     "previous attempt fixed part of the problem, repeat those edits and add the "
                     "missing ones. Do not repeat an approach that failed.")
    return "\n\n".join(parts)


# ---------------------------------------------------------------- the loop

def _try_autofix(result: RepairResult, repo_path: str, fix_cmd: str, command: str,
                 install_cmd: str | None, python_version: str, full_suite: bool,
                 baseline: set[str] | None) -> bool:
    """Attempt 0: run the formatters' own fixes, then verify like any other patch."""
    t0 = time.monotonic()
    sandbox.reset(repo_path)
    sandbox.run_in_env(result.image, repo_path, fix_cmd)
    diff = _git(repo_path, "diff")
    attempt = Attempt(0, "autofix_failed", diff=diff, explanation=(
        f"Ran the formatters' own fix command: `{fix_cmd.removesuffix('; true')}`"))
    result.history.append(attempt)
    if not diff.strip():
        attempt.outcome = "autofix_noop"
    elif not (verdict := guards.check_patch(diff)).ok:
        attempt.outcome = "rejected"
        result.cheat_rejections += 1
        logger.warning("autofix rejected by guards: %s", verdict.reasons)
    else:
        result.image, run = sandbox.apply_and_test(
            repo_path, result.image, diff, command, install_cmd=install_cmd,
            python_version=python_version, full_suite=full_suite, baseline=baseline)
        if run.exit_code == 0:
            attempt.outcome = "autofix"
            result.fixed, result.autofix = True, True
            result.diff, result.explanation = diff, attempt.explanation
    attempt.test_seconds = time.monotonic() - t0
    logger.info("autofix: %s in %.1fs", attempt.outcome, attempt.test_seconds)
    if not result.fixed:
        sandbox.reset(repo_path)
    return result.fixed


def repair(
    repo_path: str,
    image: str,
    error_text: str,
    command: str,
    *,
    llm: LLM,
    failure_type: str = "",
    install_cmd: str | None = None,
    python_version: str = "3.11",
    max_attempts: int = 3,
    full_suite: bool = True,
    baseline: set[str] | None = None,
    feedback: bool = True,
) -> RepairResult:
    """Ask the LLM for a patch, guard it, verify it in the sandbox; retry with feedback.

    On success the repo is left with the patch applied; otherwise it is reset.
    """
    result = RepairResult(fixed=False, attempts=0, image=image, model=llm.model)
    fix_cmd = autofix.fix_command(command) if failure_type == "lint" else None
    if fix_cmd and image and _try_autofix(result, repo_path, fix_cmd, command, install_cmd,
                                          python_version, full_suite, baseline):
        return result
    for n in range(1, max_attempts + 1):
        result.attempts = n
        prompt = build_prompt(repo_path, error_text, command, failure_type,
                              [a for a in result.history if a.number > 0])
        resp = llm.complete(SYSTEM_PROMPT, prompt)
        attempt = Attempt(n, "failed", prompt_chars=len(prompt),
                          prompt_tokens=resp.prompt_tokens,
                          completion_tokens=resp.completion_tokens, llm_seconds=resp.seconds)
        result.history.append(attempt)
        attempt.explanation, edits = parse_response(resp.text)
        logger.info("attempt %d: prompt %d chars, %d+%d tokens, %.1fs, %d edit(s)", n,
                    len(prompt), resp.prompt_tokens, resp.completion_tokens, resp.seconds,
                    len(edits))

        if not edits:
            attempt.outcome = "no_edit"
            attempt.feedback = ("Your reply had no valid FILE/SEARCH/REPLACE block. "
                                "Follow the reply format exactly.")
            continue
        try:
            attempt.diff = edits_to_diff(repo_path, edits)
        except EditError as e:
            attempt.outcome, attempt.feedback = "bad_edit", f"Your edit could not be applied: {e}"
            continue
        if not attempt.diff.strip():
            attempt.outcome, attempt.feedback = "no_edit", "Your edit did not change anything."
            continue

        verdict = guards.check_patch(attempt.diff)
        if not verdict.ok:
            result.cheat_rejections += 1
            attempt.outcome = "rejected"
            attempt.feedback = ("REJECTED as test tampering: " + "; ".join(verdict.reasons)
                                + ". Fix the code under test instead.")
            logger.warning("attempt %d rejected by guards: %s", n, verdict.reasons)
            continue

        t0 = time.monotonic()
        result.image, run = sandbox.apply_and_test(
            repo_path, result.image, attempt.diff, command,
            install_cmd=install_cmd, python_version=python_version, full_suite=full_suite,
            baseline=baseline)
        attempt.test_seconds = time.monotonic() - t0
        logger.info("attempt %d: sandbox %s exit=%d in %.1fs", n, run.phase, run.exit_code,
                    attempt.test_seconds)
        if run.exit_code == 0:
            attempt.outcome = "fixed"
            result.fixed, result.diff, result.explanation = True, attempt.diff, attempt.explanation
            return result
        new_error = log_parser.extract_error_context(run.output, max_chars=4_000)
        regression = next((ln for ln in run.output.splitlines()
                           if ln.startswith("[ci-doctor] REGRESSION")), "")
        if regression:  # the target passed but other tests broke: say which, up front
            new_error = f"{regression.removeprefix('[ci-doctor] ')}\n{new_error}"
        attempt.feedback = f"Still failing ({run.phase} phase, exit {run.exit_code}):\n{new_error}"
        if not feedback:  # ablation: don't tell the LLM what the new error is
            attempt.feedback = "Still failing after your patch."

    sandbox.reset(repo_path)
    return result
