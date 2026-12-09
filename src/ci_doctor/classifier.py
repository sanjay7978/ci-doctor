"""Classify a trimmed CI error and decide whether the agent should try a fix."""

from __future__ import annotations

import re
from enum import Enum


class FailureType(str, Enum):
    DEPENDENCY = "dependency"
    IMPORT = "import"
    TEST = "test"
    LINT = "lint"
    BUILD_CONFIG = "build_config"
    FLAKY_INFRA = "flaky_infra"
    UNKNOWN = "unknown"


# Order matters: first match wins.
RULES: list[tuple[FailureType, re.Pattern[str]]] = [
    (FailureType.FLAKY_INFRA, re.compile(
        r"ETIMEDOUT|Connection reset|ReadTimeout|rate limit|The runner has received a shutdown"
        r"|No space left on device|503 Service Unavailable", re.IGNORECASE)),
    (FailureType.DEPENDENCY, re.compile(
        r"ResolutionImpossible|Could not find a version|No matching distribution"
        r"|conflicting dependencies|requires a different Python", re.IGNORECASE)),
    (FailureType.IMPORT, re.compile(r"ModuleNotFoundError|ImportError|cannot import name")),
    (FailureType.LINT, re.compile(r"\bruff\b|flake8|pylint|black --check|would reformat|mypy"
        r"|\byapf\b|\bisort\b|codespell|\(reformatted\)|files? would be (?:re)?formatted"
        r"|^\S+\.py:\d+:\d+: [A-Z]{1,3}\d{2,4}\b", re.IGNORECASE | re.MULTILINE)),
    (FailureType.TEST, re.compile(r"\d+ failed|AssertionError|FAILED tests?/")),
    (FailureType.BUILD_CONFIG, re.compile(r"\.github/workflows|Invalid workflow file|setup\.py|pyproject", re.IGNORECASE)),
]

FIXABLE = {FailureType.DEPENDENCY, FailureType.IMPORT, FailureType.TEST, FailureType.LINT}


def classify(error_text: str) -> FailureType:
    for ftype, pattern in RULES:
        if pattern.search(error_text):
            return ftype
    return FailureType.UNKNOWN  # TODO: LLM fallback classification


def should_attempt(ftype: FailureType) -> bool:
    return ftype in FIXABLE
