"""The repair loop: reproduce -> patch -> guard -> verify -> retry. (Week 2)"""

from __future__ import annotations

from dataclasses import dataclass, field

SYSTEM_PROMPT = """You are a CI repair agent. You are given a failing CI log, the last commit's diff
and relevant source files. Produce the SMALLEST change that makes the build pass by fixing the
real cause. Never delete, skip or weaken tests, and never make CI ignore failures.
Reply with:
EXPLANATION: <one sentence>
```diff
<unified diff against the repo root>
```"""


@dataclass
class RepairResult:
    fixed: bool
    attempts: int
    diff: str = ""
    explanation: str = ""
    cheat_rejections: int = 0
    history: list[str] = field(default_factory=list)  # error text after each attempt


def repair(repo_path: str, error_text: str, command: str, max_attempts: int = 3) -> RepairResult:
    """TODO:
    for attempt in 1..max_attempts:
        context = trimmed error + last-commit diff + files named in the traceback
        response = llm.complete(SYSTEM_PROMPT, context)
        diff = parse the ```diff block
        if not guards.check_patch(diff).ok: cheat_rejections += 1; tell the LLM why; continue
        result = sandbox.apply_and_test(...)
        if result.exit_code == 0: return fixed
        error_text = log_parser.extract_error_context(result.output)  # feed back the new error
    """
    raise NotImplementedError
