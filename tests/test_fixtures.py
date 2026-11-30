"""Regression tests on real failed GitHub Actions logs saved in tests/fixtures/."""

from pathlib import Path

import pytest

from ci_doctor import classifier, log_parser

FIXTURES = Path(__file__).parent / "fixtures"

# (file stem, expected type, substring of the expected signature)
CASES = [
    ("encode_httpx_46307152808", "test", "httpx.InvalidURL: Invalid port"),
    ("fastapi_fastapi_46301054141", "test", "ZeroDivisionError: division by zero"),
    ("pallets_flask_34727211038", "lint", "pre-commit hook failed: ruff-check, ruff-format"),
    ("pallets_flask_37633292268", "lint", "Found 1 error in 1 file"),
    ("pandas-dev_pandas_46343914520", "lint", "pre-commit hook failed: mypy"),
    ("pandas-dev_pandas_46345990183", "test",
     "FAILED pandas/tests/dtypes/test_inference.py::test_infer_dtype_mixed_bool_float_int"),
    ("psf_requests_41486150842", "lint", "pre-commit hook failed: ruff-format"),
    ("pydantic_pydantic_46361333629", "lint", "pre-commit hook failed: lint"),
    ("pytest-dev_pytest_46273637594", "test",
     "FAILED testing/test_pytester.py::test_run_stdin_bytes_timeout"),
    ("scikit-learn_scikit-learn_46224242592", "lint", "lint: E501, I001"),
    # our own repos that fail on purpose (github.com/sanjay7978/cidoc-test-*)
    ("sanjay7978_cidoc-test-import_46394410184", "import",
     "ImportError: cannot import name 'Iterable' from 'collections'"),
    ("sanjay7978_cidoc-test-deps_46394426989", "dependency",
     "Cannot install -r requirements.txt (line 1) and charset-normalizer==1.4.1"),
    ("sanjay7978_cidoc-test-logic_46394448115", "test", "AssertionError: assert 5.0 == 45.0"),
    ("sanjay7978_cidoc-test-logic_46394448236", "lint", "lint: F401, F541"),
    ("scikit-learn_scikit-learn_46281559819", "unknown", ""),
]


@pytest.mark.parametrize(("stem", "ftype", "sig"), CASES)
def test_real_log(stem: str, ftype: str, sig: str) -> None:
    raw = (FIXTURES / f"{stem}.log").read_text(errors="ignore")
    text = log_parser.extract_error_context(raw)
    assert len(text) <= 12_000 + 50
    assert "Post job cleanup" not in text
    assert classifier.classify(text).value == ftype
    if text.startswith("##[group]Run "):
        assert not text.startswith("##[group]Run actions/")  # it's the failing step
    assert sig in log_parser.error_signature(text)


def test_failed_step_lines_isolates_step() -> None:
    lines = [
        "##[group]Run pip install .", "ok", "##[endgroup]",
        "##[group]Run pytest", "E   AssertionError: boom", "1 failed",
        "##[error]Process completed with exit code 1.",
        "Post job cleanup.", "git config --unset foo",
    ]
    out = log_parser.failed_step_lines(lines)
    assert out[0] == "##[group]Run pytest"
    assert out[-1].startswith("##[error]Process completed")
