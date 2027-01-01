"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import re

from .errors import GiveawayError
from .i18n import N_, tr, tr_count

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

# The names are accepted in every language of the bot, whatever the one of the server is.
_UNITS = (
    # Months go before minutes, as "mo" also starts with "m".
    (r"mo|months?|mes(?:es?|os|i)?|mois|m[eê]s|monate?n?", 30 * DAY),
    (
        r"w|weeks?|sem(?:ana)?s?|semaines?|setman(?:a|es)|settiman[ae]|wochen?",
        7 * DAY,
    ),
    (r"d|days?|d[ií]as?|dies|j|jours?|g|giorn[oi]|tage?n?", DAY),
    (r"h|hrs?|hours?|hor(?:as?|es)|heures?|or[ae]|std|stunden?", 3600),
    (r"m|mins?|minut(?:es?|en?|os?|i|s)?", 60),
    (
        r"s|secs?|seconds?|seg(?:undo)?s?|segons?|secondes?|second[oi]|sek(?:unden?)?",
        1,
    ),
)
_PART = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*([^\W\d_]+)(?:\s|,|(?:and|und|et|y|i|e)\b)*", re.IGNORECASE
)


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
                tr(
                    "I do not understand “{text}”. Write a number and a unit, like `30m`, `2h 30m` or `3 days`.",
                    text=text[:50],
                )
            )
        total += float(found[1].replace(",", ".")) * seconds
        position = found.end()
    if not text or total < minimum:
        raise GiveawayError(
            tr("It has to be at least {time}.", time=format_duration(minimum))
        )
    if total > maximum:
        raise GiveawayError(
            tr("It can be at most {time}.", time=format_duration(maximum))
        )
    return round(total)


def format_duration(seconds: int) -> str:
    """Write a duration with its two biggest units, like ``2 days 4 hours``."""
    parts = []
    for one, many, value in (
        (N_("{n} day"), N_("{n} days"), DAY),
        (N_("{n} hour"), N_("{n} hours"), 3600),
        (N_("{n} minute"), N_("{n} minutes"), 60),
        (N_("{n} second"), N_("{n} seconds"), 1),
    ):
        amount, seconds = divmod(seconds, value)
        if amount:
            parts.append(tr_count(amount, one, many))
    return " ".join(parts[:2]) or tr_count(0, "{n} second", "{n} seconds")


def short_duration(seconds: int) -> str:
    """Write a duration so that it can be edited and parsed again, like ``2d 4h``."""
    parts = []
    for name, value in (("d", DAY), ("h", 3600), ("m", 60), ("s", 1)):
        amount, seconds = divmod(seconds, value)
        if amount:
            parts.append(f"{amount}{name}")
    return " ".join(parts)
