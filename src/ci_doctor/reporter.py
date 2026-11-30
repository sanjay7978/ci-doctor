"""PR body and comment text. (Week 3)"""

from __future__ import annotations


def pr_body(explanation: str, failure_type: str, attempts: int, test_summary: str) -> str:
    return (
        "## 🩺 CI Doctor fix\n\n"
        f"**Cause:** {explanation}\n\n"
        f"**Failure type:** `{failure_type}` · **Attempts:** {attempts}\n\n"
        f"**Verified in sandbox:** {test_summary}\n\n"
        "_Please review before merging. CI Doctor never merges automatically._"
    )


def diagnosis_comment(failure_type: str, diagnosis: str) -> str:
    return (
        "## 🩺 CI Doctor diagnosis\n\n"
        f"Couldn't produce a verified fix (`{failure_type}`).\n\n"
        f"**Likely cause:** {diagnosis}"
    )
