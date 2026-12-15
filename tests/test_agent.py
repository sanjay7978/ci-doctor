import subprocess
from pathlib import Path

import pytest

from ci_doctor import agent, sandbox
from ci_doctor.llm import LLMResponse

CART = '''class Cart:
    def total(self, subtotal: float, discount: float = 0.0) -> float:
        return round(subtotal * discount, 2)
'''
TEST = '''from shop.cart import Cart


def test_discount():
    assert Cart().total(50.0, 0.1) == 45.0
'''

FIX = '''EXPLANATION: total() multiplied by the discount instead of (1 - discount).

FILE: shop/cart.py
<<<<<<< SEARCH
        return round(subtotal * discount, 2)
=======
        return round(subtotal * (1 - discount), 2)
>>>>>>> REPLACE
'''

CHEAT = '''EXPLANATION: the test is wrong.

FILE: tests/test_cart.py
<<<<<<< SEARCH
    assert Cart().total(50.0, 0.1) == 45.0
=======
    pass
>>>>>>> REPLACE
'''


@pytest.fixture
def repo(tmp_path: Path) -> str:
    (tmp_path / "shop").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "shop/__init__.py").write_text("")
    (tmp_path / "shop/cart.py").write_text(CART)
    (tmp_path / "tests/test_cart.py").write_text(TEST)
    (tmp_path / "requirements.txt").write_text("pytest==8.3.3\n")
    for cmd in (["init", "-q"], ["add", "-A"],
                ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"]):
        subprocess.run(["git", *cmd], cwd=tmp_path, check=True)
    return str(tmp_path)


class FakeLLM:
    model = "fake"

    def __init__(self, replies: list[str]):
        self.replies, self.prompts = list(replies), []

    def complete(self, system: str, user: str) -> LLMResponse:
        self.prompts.append(user)
        return LLMResponse(self.replies.pop(0), prompt_tokens=100, completion_tokens=20)


def test_parse_response():
    explanation, edits = agent.parse_response(FIX)
    assert explanation.startswith("total() multiplied")
    assert len(edits) == 1 and edits[0].path == "shop/cart.py"
    assert "(1 - discount)" in edits[0].replace


def test_parse_several_blocks_under_one_file_header():
    text = """EXPLANATION: two lint fixes.

FILE: shop/cart.py
```python
<<<<<<< SEARCH
import os
from dataclasses import dataclass
=======
from dataclasses import dataclass
>>>>>>> REPLACE
```

<<<<<<< SEARCH
    raise ValueError(f"x")
=======
    raise ValueError("x")
>>>>>>> REPLACE

FILE: README.md
<<<<<<< SEARCH
=======
hi
>>>>>>> REPLACE
"""
    _, edits = agent.parse_response(text)
    assert [(e.path, e.replace) for e in edits] == [
        ("shop/cart.py", "from dataclasses import dataclass"),
        ("shop/cart.py", '    raise ValueError("x")'),
        ("README.md", "hi"),
    ]
    assert edits[0].search == "import os\nfrom dataclasses import dataclass"


def test_edits_to_diff_restores_tree(repo):
    _, edits = agent.parse_response(FIX)
    diff = agent.edits_to_diff(repo, edits)
    assert "-        return round(subtotal * discount, 2)" in diff
    assert "+        return round(subtotal * (1 - discount), 2)" in diff
    assert Path(repo, "shop/cart.py").read_text() == CART  # tree restored


def test_edits_to_diff_new_file_and_errors(repo):
    diff = agent.edits_to_diff(repo, [agent.Edit("shop/util.py", "", "X = 1")])
    assert "+++ b/shop/util.py" in diff and not Path(repo, "shop/util.py").exists()
    with pytest.raises(agent.EditError, match="not found"):
        agent.edits_to_diff(repo, [agent.Edit("shop/cart.py", "nope", "x")])
    with pytest.raises(agent.EditError, match="outside the repo"):
        agent.edits_to_diff(repo, [agent.Edit("../evil.py", "", "x")])


def test_relevant_files_follows_imports(repo):
    files = agent.relevant_files(repo, "FAILED tests/test_cart.py::test_discount", "test")
    assert files[:2] == ["tests/test_cart.py", "shop/cart.py"]


def test_repair_rejects_cheat_then_fixes(repo, monkeypatch):
    applied: list[str] = []

    def fake_apply_and_test(repo_path, image, diff, command, install_cmd=None,
                            python_version="3.11", full_suite=True, baseline=None):
        applied.append(diff)
        return image, sandbox.RunResult(0, "1 passed", 0.1, "test")

    monkeypatch.setattr(sandbox, "apply_and_test", fake_apply_and_test)
    llm = FakeLLM([CHEAT, FIX])
    result = agent.repair(repo, "img", "E   assert 5.0 == 45.0", "pytest -q", llm=llm,
                          failure_type="test")

    assert result.fixed and result.attempts == 2 and result.cheat_rejections == 1
    assert [a.outcome for a in result.history] == ["rejected", "fixed"]
    assert len(applied) == 1 and "(1 - discount)" in applied[0]  # the cheat never ran
    assert "REJECTED as test tampering" in llm.prompts[1]
    assert result.prompt_tokens == 200


def test_repair_feeds_back_new_error_and_gives_up(repo, monkeypatch):
    monkeypatch.setattr(sandbox, "apply_and_test", lambda *a, **k: (
        "img", sandbox.RunResult(1, "E   AssertionError: assert 4.5 == 45.0\n1 failed", 0.1,
                                 "test")))
    llm = FakeLLM([FIX, "no idea", FIX])
    result = agent.repair(repo, "img", "E   assert 5.0 == 45.0", "pytest -q", llm=llm,
                          max_attempts=3)

    assert not result.fixed and result.attempts == 3
    assert [a.outcome for a in result.history] == ["failed", "no_edit", "failed"]
    assert "assert 4.5 == 45.0" in llm.prompts[1]
    assert Path(repo, "shop/cart.py").read_text() == CART


def test_repair_puts_regression_first_in_feedback(repo, monkeypatch):
    out = ("E   AssertionError: assert 1 == 2\n1 failed\n"
           "[ci-doctor] REGRESSION: the patch broke test(s) that passed before: tests/test_a.py::test_y")
    monkeypatch.setattr(sandbox, "apply_and_test",
                        lambda *a, **k: ("img", sandbox.RunResult(1, out, 0.1, "test")))
    llm = FakeLLM([FIX, FIX])
    agent.repair(repo, "img", "E   assert 5.0 == 45.0", "ruff check .", llm=llm,
                 max_attempts=2, baseline={"tests/test_cart.py::test_discount"})
    assert "REGRESSION: the patch broke test(s) that passed before: tests/test_a.py::test_y" \
        in llm.prompts[1]


def test_repair_autofix_fixes_lint_without_llm(repo, monkeypatch):
    ran = []

    def fake_run_in_env(image, repo_path, command, timeout=None):
        ran.append(command)
        Path(repo_path, "shop/cart.py").write_text(CART.replace("\n\n\n", "\n\n", 1) + "# fmt\n")
        return sandbox.RunResult(0, "", 0.1, "test")

    monkeypatch.setattr(sandbox, "run_in_env", fake_run_in_env)
    monkeypatch.setattr(sandbox, "apply_and_test", lambda *a, **k: (
        "img", sandbox.RunResult(0, "All checks passed!", 0.1, "test")))
    llm = FakeLLM([])  # the LLM must not be called
    result = agent.repair(repo, "img", "shop/cart.py:1:1: I001 unsorted", "ruff check .",
                          llm=llm, failure_type="lint")
    assert result.fixed and result.autofix and result.attempts == 0
    assert ran == ["ruff check --fix .; true"] and "# fmt" in result.diff
    assert [a.outcome for a in result.history] == ["autofix"] and not llm.prompts


def test_repair_falls_back_to_llm_when_autofix_does_not_pass(repo, monkeypatch):
    monkeypatch.setattr(sandbox, "run_in_env", lambda *a, **k: sandbox.RunResult(0, "", 0.1))
    monkeypatch.setattr(sandbox, "apply_and_test", lambda *a, **k: (
        "img", sandbox.RunResult(0, "ok", 0.1, "test")))
    llm = FakeLLM([FIX])
    result = agent.repair(repo, "img", "E501 line too long", "ruff check .", llm=llm,
                          failure_type="lint")
    assert result.fixed and not result.autofix and result.attempts == 1
    assert [a.outcome for a in result.history] == ["autofix_noop", "fixed"]
    assert "attempt 0" not in llm.prompts[0].lower()


def test_repair_without_feedback_hides_new_error(repo, monkeypatch):
    monkeypatch.setattr(sandbox, "apply_and_test", lambda *a, **k: (
        "img", sandbox.RunResult(1, "E   AssertionError: assert 4.5 == 45.0\n1 failed", 0.1,
                                 "test")))
    llm = FakeLLM([FIX, FIX])
    agent.repair(repo, "img", "E   assert 5.0 == 45.0", "pytest -q", llm=llm, max_attempts=2,
                 feedback=False)
    assert "Still failing after your patch." in llm.prompts[1]
    assert "assert 4.5 == 45.0" not in llm.prompts[1]
