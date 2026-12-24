"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

__all__ = ("SupportError",)


class SupportError(Exception):
    """Something the user has to know. Its message is shown to them, also in the dashboard."""
