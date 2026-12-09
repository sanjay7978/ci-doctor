from ci_doctor import autofix, sandbox


def test_fix_command_rewrites_checks_into_fixes():
    cmd = "ruff check examples tests src\nruff format examples tests src --check"
    assert autofix.fix_command(cmd) == (
        "ruff check --fix examples tests src; ruff format examples tests src; true")
    assert autofix.fix_command("black --check . && isort --check-only --diff .") == (
        "black .; isort .; true")
    assert autofix.fix_command("python -m black --diff src") == "python -m black src; true"
    assert autofix.fix_command(
        "yapf --diff --recursive ./ --exclude 'a b/*'") == (
        "yapf --in-place --recursive ./ --exclude 'a b/*'; true")
    assert autofix.fix_command("ruff .") == "ruff --fix .; true"


def test_fix_command_none_for_tools_without_fixes():
    assert autofix.fix_command("flake8 . && mypy src") is None
    assert autofix.fix_command("pytest -q") is None
    assert autofix.fix_command("") is None
    # mixed: only the fixable part is run
    assert autofix.fix_command("flake8 . && black --check .") == "black .; true"


def test_with_system_tools_adds_make_only_when_used(tmp_path):
    assert sandbox.with_system_tools(str(tmp_path), "pytest -q", "pip install x") == "pip install x"
    out = sandbox.with_system_tools(str(tmp_path), "make quality", "pip install -e .")
    assert out.startswith("(command -v make") and out.endswith("&& pip install -e .")
    assert "apt-get install" in sandbox.with_system_tools(str(tmp_path), "cd x && make test", None)
    assert sandbox.with_system_tools(str(tmp_path), "cmake --build .", None) is None
