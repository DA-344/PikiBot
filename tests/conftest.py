"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit

import pytest

URL = os.environ.get("TEST_DATABASE_URL", "")


@pytest.fixture(scope="session")
def database_url() -> str:
    """A disposable database with the migrations applied. The tests delete what it has."""
    if not URL:
        pytest.skip("Set TEST_DATABASE_URL")
    if urlsplit(URL).hostname not in ("localhost", "127.0.0.1", "::1"):
        pytest.exit("The tests only run in a local database")
    return URL
