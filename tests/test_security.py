"""Safety and privacy checks over the deliverable itself.

This order's data rule is simple and testable: fictional data only, no real person or company, no
personal contact details, no credential in the tree, and no third-party SDK that could send
anything abroad. These tests read the delivered files, so they fail if such content creeps in.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"
CODE_SUFFIXES = {".py", ".md", ".sh", ".sql", ".yml", ".toml", ".txt", ".ini"}

FORBIDDEN_IMPORTS = (
    "import httpx",
    "import requests",
    "from httpx",
    "from requests",
    "import aiohttp",
    "import socket",
    "import smtplib",
    "from urllib.request",
    "import urllib.request",
    "import boto3",
    "import openai",
)
CREDENTIAL_PATTERNS = (
    r"AKIA[0-9A-Z]{16}",
    r"ghp_[A-Za-z0-9]{20,}",
    r"github_pat_[A-Za-z0-9_]{20,}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"sk-[A-Za-z0-9]{20,}",
    r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.",
)
PERSONAL_PATTERNS = (
    r"[\w.+-]+@[\w-]+\.[a-z]{2,}",  # e-mail address
    r"\b1[3-9]\d{9}\b",  # mainland mobile number
    r"\b01\d-\d{3,4}-\d{4}\b",  # Korean landline
    r"\b\d{6}-\d{7}\b",  # Korean resident registration number shape
)


SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", ".venv-clean", ".pgdata",
             ".pytest_cache", ".mypy_cache", ".ruff_cache", "deliver"}


def deliverable_files() -> list[Path]:
    """The delivered files only: a local virtualenv or data directory is not part of the order."""
    return [
        path
        for path in ROOT.rglob("*")
        if path.is_file()
        and not SKIP_DIRS & set(path.parts)
        and path.suffix in CODE_SUFFIXES
    ]


def test_app_package_makes_no_outbound_calls() -> None:
    for path in APP.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for banned in FORBIDDEN_IMPORTS:
            assert banned not in text, (path, banned)


def test_no_credential_shaped_string_in_the_tree() -> None:
    for path in deliverable_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in CREDENTIAL_PATTERNS:
            assert not re.search(pattern, text), (path, pattern)


def test_no_personal_contact_details_in_the_tree() -> None:
    for path in deliverable_files():
        if path.name == "test_security.py":
            continue  # this file spells the patterns themselves
        text = path.read_text(encoding="utf-8", errors="ignore")
        for pattern in PERSONAL_PATTERNS:
            match = re.search(pattern, text)
            assert not match, (path, match.group(0) if match else "")


def test_fixtures_use_fictional_identifiers_only() -> None:
    conftest = (ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    assert "11111111-1111-1111-1111-111111111111" in conftest
    assert "example.com" not in conftest


def test_readme_states_the_data_handling_rule() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    lowered = readme.lower()
    assert "虚构" in readme
    assert "环境变量" in readme
    assert "境外" in readme
    assert "data handling and safety" in lowered


@pytest.mark.parametrize("pattern", PERSONAL_PATTERNS)
def test_the_personal_patterns_actually_match_their_target(pattern: str) -> None:
    samples = {
        PERSONAL_PATTERNS[0]: "someone@example.org",
        PERSONAL_PATTERNS[1]: "13800001111",
        PERSONAL_PATTERNS[2]: "010-1234-5678",
        PERSONAL_PATTERNS[3]: "900101-1234567",
    }
    assert re.search(pattern, samples[pattern])
