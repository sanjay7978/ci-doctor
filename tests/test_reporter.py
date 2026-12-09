from ci_doctor import reporter

DIFF = (
    "--- a/src/x.py\n+++ b/src/x.py\n@@ -1 +1 @@\n-a\n+b\n"
    "--- a/README.md\n+++ b/README.md\n@@ -1 +1 @@\n-a\n+```\n"
)


def _body(**kw):
    args = {
        "explanation": "Pin foo.", "failure_type": "dependency", "attempts": 2, "model": "m",
        "run_url": "https://x/run/1", "command": "pytest -x", "verification": "Tests pass.",
        "diff": DIFF, "prompt_tokens": 10, "completion_tokens": 5, "cheat_rejections": 1,
    }
    args.update(kw)
    return reporter.pr_body(**args)


def test_title_short_and_fallback():
    assert reporter.pr_title("lint", "Missing import of os. More text.") == (
        "CI Doctor: Missing import of os")
    long = reporter.pr_title("lint", "x" * 200)
    assert len(long) <= 72 and long.endswith("...")
    assert reporter.pr_title("lint", "  ") == "CI Doctor: fix lint failure"


def test_body_contents_and_fence_safety():
    b = _body()
    assert "- `src/x.py`" in b and "- `README.md`" in b
    assert "Tests pass." in b and "pytest -x" in b and "https://x/run/1" in b
    assert "Tampering rejections:** 1" in b
    assert b.rstrip().endswith("CI Doctor never merges automatically._")
    assert "<details>" in b and "````diff" in b  # diff contains ```, fence is longer


def test_body_truncates_long_diff():
    diff = "+++ b/f.py\n" + "\n".join(f"+l{i}" for i in range(500))
    b = _body(diff=diff, run_url="")
    assert "Diff truncated" in b and "+l499" not in b and "Failed run" not in b


def test_diagnosis_truncation_and_attempts():
    excerpt = "\n".join(f"line{i}" for i in range(200)) + "\n```\nend"
    c = reporter.diagnosis_comment(
        failure_type="test", signature="sig", error_excerpt=excerpt,
        attempts=[(1, "rejected", "a | b"), (2, "failed", "x")],
        reason="No verified fix after 3 attempts", run_url="https://x/run/1", model="",
    )
    assert "No verified fix after 3 attempts" in c and "line0\n" not in c and "end" in c
    assert "````" in c and "a \\| b" in c and "| 2 | failed | x |" in c
    assert "Model:" not in c and "Nothing was changed" in c
