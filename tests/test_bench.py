from ci_doctor import bench

WORKFLOW = """
name: Lint
on: [push]
jobs:
  check_code_quality:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python-version: ["3.9", "3.10"]
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: ${{ matrix.python-version }}
      - name: Install
        run: |
          python -m pip install --upgrade pip
          pip install .[quality]
          pip install -r ${{ matrix.reqs }}
          echo done
      - name: Check quality
        run: ruff check src
      - name: Later
        run: pip install never-used
"""
LOG = """##[group]Run ruff check src
\x1b[36;1mruff check src\x1b[0m
shell: /usr/bin/bash -e {0}
##[endgroup]
src/a.py:1:1: F401 [*] `os` imported but unused
Found 1 error.
##[error]Process completed with exit code 1.
"""


def _case(**kw) -> bench.Case:
    base = {"id": 1, "repo": "o/r", "sha_fail": "f" * 40, "sha_success": "s" * 40,
            "difficulty": 0, "workflow_name": "Lint", "workflow": WORKFLOW, "log": LOG,
            "step_file": "check_code_quality/5_Check quality.txt", "gold_diff": ""}
    return bench.Case(**{**base, **kw})


def test_workflow_setup_takes_installs_before_failing_step_and_matrix_version():
    install, pyver = bench.workflow_setup(_case())
    assert install == ("python -m pip install --upgrade pip\npip install .[quality]\n"
                       "pip install -r \necho done")  # whole step; unknown ${{ }} -> ''
    assert pyver == "3.9"  # first matrix value, kept as a string


def test_workflow_setup_prefers_version_from_log_and_falls_back_on_step_number():
    log = "Successfully set up CPython (3.8.18)\n" + LOG
    install, pyver = bench.workflow_setup(_case(log=log, step_file="check_code_quality/5_x.txt"))
    assert pyver == "3.8" and install.startswith("python -m pip install --upgrade pip")
    assert bench.workflow_setup(_case(workflow="::: not yaml")) == (None, "3.11")


def test_scope():
    assert bench.scope(_case()) == ""
    tox = LOG.replace("ruff check src", "tox -e lint")  # header + script line
    assert "tox" in bench.scope(_case(log=tox))
    assert "uses:" in bench.scope(_case(log="Error: something\n##[error]boom"))


def test_to_job():
    job = bench.to_job(_case(commit_link="https://github.com/o/r/commit/f"))
    assert job.head_sha == "f" * 40 and job.failed_step == "Check quality"
    assert job.run_id == 1 and job.branch == "" and job.run_url.endswith("/commit/f")


def test_matrix_job_label_and_name_template():
    wf = """
jobs:
  run-tests:
    strategy:
      matrix:
        python: ["3.8", "3.11"]
        install: [full]
    steps:
      - uses: actions/setup-python@v5
        with:
          python-version: ${{ matrix.python }}
      - name: Install
        run: pip install .[dev-${{ matrix.install }}]
      - name: Run tests
        run: pytest
  docs:
    steps:
      - run: pip install .[docs]
"""
    install, pyver = bench.workflow_setup(_case(workflow=wf, log="x",
                                                step_file="run-tests (3.11, full)/4_Run tests.txt"))
    assert (install, pyver) == ("pip install .[dev-full]", "3.11")
    tmpl = wf.replace("  run-tests:\n", "  tests:\n    name: Py ${{ matrix.python }}\n")
    install, pyver = bench.workflow_setup(_case(workflow=tmpl, log="x",
                                                step_file="Py 3.8/4_Run tests.txt"))
    assert pyver == "3.8" and install.startswith("pip install .[dev-")


def test_pin_to_date():
    out = bench.pin_to_date("pip install --progress-bar off -U .[x]\npython -m pip install y",
                            "2024-01-01T00:00:00Z")
    assert "UV_EXCLUDE_NEWER=2024-01-01T00:00:00Z" in out
    assert "uv pip install --system -U .[x]" in out and "uv pip install --system y" in out
    assert out.endswith("pip install --progress-bar off -U .[x]\npython -m pip install y\n)")
    assert bench.pin_to_date("pip install x", "") == "pip install x"


def test_pin_to_date_strips_pip_only_flags():
    out = bench.pin_to_date("pip install -q --disable-pip-version-check --no-input -e .", "2023-01-01")
    assert "uv pip install --system -q -e ." in out
