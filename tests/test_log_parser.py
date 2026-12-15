from ci_doctor import classifier, log_parser

LOG = "\n".join(
    [f"2026-11-30T06:00:{i:02d}.0000000Z Collecting package{i}" for i in range(50)]
    + [
        "2026-11-30T06:01:00.0000000Z Traceback (most recent call last):",
        '2026-11-30T06:01:00.0000000Z   File "app/main.py", line 1, in <module>',
        "2026-11-30T06:01:00.0000000Z     from werkzeug.urls import url_quote",
        "2026-11-30T06:01:00.0000000Z ImportError: cannot import name 'url_quote' from 'werkzeug.urls'",
        "2026-11-30T06:01:01.0000000Z ##[error]Process completed with exit code 1.",
    ]
)


def test_trims_noise_and_keeps_error():
    out = log_parser.extract_error_context(LOG)
    assert "ImportError" in out
    assert "package0" not in out
    assert "2026-11-30T" not in out


def test_signature():
    out = log_parser.extract_error_context(LOG)
    assert log_parser.error_signature(out).startswith("ImportError: cannot import name")


def test_classify_import():
    out = log_parser.extract_error_context(LOG)
    assert classifier.classify(out) == classifier.FailureType.IMPORT
    assert classifier.should_attempt(classifier.FailureType.IMPORT)


def test_flaky_is_skipped():
    ftype = classifier.classify("Error: connect ETIMEDOUT 140.82.112.3:443")
    assert ftype == classifier.FailureType.FLAKY_INFRA
    assert not classifier.should_attempt(ftype)


STEPS_LOG = "\n".join([  # noqa: FLY002
    "##[group]Run actions/setup-python@v5",
    "with:",
    "  python-version: 3.11",
    "##[endgroup]",
    "Successfully set up CPython (3.11.18)",
    "##[group]Run pip install -r requirements.txt",
    "\x1b[36;1mpip install -r requirements.txt\x1b[0m",
    "shell: /usr/bin/bash -e {0}",
    "##[endgroup]",
    "##[group]Run ruff check .",
    "\x1b[36;1mruff check .\x1b[0m",
    "shell: /usr/bin/bash -e {0}",
    "##[endgroup]",
    "shop/cart.py:3:8: F401 [*] `os` imported but unused",
    "shop/cart.py:13:30: F541 [*] f-string without any placeholders",
    "Found 2 errors.",
    "##[error]Process completed with exit code 1.",
    "Post job cleanup.",
])


def test_parse_steps_and_commands():
    steps = log_parser.parse_steps(STEPS_LOG)
    assert [st.is_action for st in steps] == [True, False, False]
    assert [st.failed for st in steps] == [False, False, True]
    assert log_parser.failing_command(STEPS_LOG) == "ruff check ."
    assert log_parser.install_commands(STEPS_LOG) == ["pip install -r requirements.txt"]
    assert log_parser.python_version(STEPS_LOG) == "3.11"


def test_lint_signature_lists_rule_codes():
    text = log_parser.extract_error_context(STEPS_LOG)
    assert text.startswith("##[group]Run ruff check .")
    assert log_parser.error_signature(text) == "lint: F401, F541"


def test_signatures_match():
    assert log_parser.signatures_match("lint: F401", "lint: F401")
    assert log_parser.signatures_match("ImportError: x", "ImportError: x (y)")
    assert not log_parser.signatures_match("", "")
    assert not log_parser.signatures_match("lint: F401", "AssertionError: 1 == 2")


def test_formatter_signatures():
    sig = log_parser.error_signature
    assert sig("ERROR: /w/a.py Imports are incorrectly sorted and/or formatted.") == "format: isort"
    assert sig("would reformat src/a.py\nOh no! 1 file would be reformatted.") == "format: black"
    assert sig("--- original/sky/a.py\n+++ reformatted/sky/a.py\n@@ -1 +1 @@") == "format: diff"
    assert sig("--- a/x.py\n+++ b/x.py") == ""  # an ordinary diff is not a formatter
