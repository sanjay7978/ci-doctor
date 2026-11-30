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
