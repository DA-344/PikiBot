"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import re

from .errors import GiveawayError

__all__ = (
    "DAY",
    "MAX_DURATION",
    "MIN_DURATION",
    "format_duration",
    "parse_duration",
    "short_duration",
)

DAY = 86_400
MIN_DURATION = 10
MAX_DURATION = 365 * DAY

_UNITS = (
    # Months go before minutes, as "mo" also starts with "m". The Spanish names are accepted too.
    (r"mo|months?|mes(?:es)?", 30 * DAY),
    (r"w|weeks?|sem(?:ana)?s?", 7 * DAY),
    (r"d|days?|d[ií]as?", DAY),
    (r"h|hrs?|hours?|horas?", 3600),
    (r"m|mins?|minutes?|minutos?", 60),
    (r"s|secs?|seconds?|seg(?:undo)?s?", 1),
)
_PART = re.compile(r"(\d+(?:[.,]\d+)?)\s*([a-zí]+)(?:\s|,|and\b|y\b)*", re.IGNORECASE)


def parse_duration(
    text: str, *, minimum: int = MIN_DURATION, maximum: int = MAX_DURATION
) -> int:
    """Seconds of a duration such as ``2h 30m`` or ``3 days``."""
    text = text.strip()
    total, position = 0.0, 0
    while position < len(text):
        found = _PART.match(text, position)
        seconds = found and next(
            (
                value
                for unit, value in _UNITS
                if re.fullmatch(unit, found[2], re.IGNORECASE)
            ),
            None,
        )
        if not found or not seconds:
            raise GiveawayError(
                f"I do not understand “{text[:50]}”. Write a number and a unit, like `30m`, `2h 30m` or `3 days`."
            )
        total += float(found[1].replace(",", ".")) * seconds
        position = found.end()
    if not text or total < minimum:
        raise GiveawayError(f"It has to be at least {format_duration(minimum)}.")
    if total > maximum:
        raise GiveawayError(f"It can be at most {format_duration(maximum)}.")
    return round(total)


def format_duration(seconds: int) -> str:
    """Write a duration with its two biggest units, like ``2 days 4 hours``."""
    parts = []
    for name, value in (("day", DAY), ("hour", 3600), ("minute", 60), ("second", 1)):
        amount, seconds = divmod(seconds, value)
        if amount:
            parts.append(f"{amount} {name}{'s' if amount > 1 else ''}")
    return " ".join(parts[:2]) or "0 seconds"


def short_duration(seconds: int) -> str:
    """Write a duration so that it can be edited and parsed again, like ``2d 4h``."""
    parts = []
    for name, value in (("d", DAY), ("h", 3600), ("m", 60), ("s", 1)):
        amount, seconds = divmod(seconds, value)
        if amount:
            parts.append(f"{amount}{name}")
    return " ".join(parts)
