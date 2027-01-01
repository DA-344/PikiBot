"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# The texts of the module, in the language of the server that is being answered. It is not named ``_``
# because that is the name of the values that are not used. Run ``make i18n-extract`` after changing a text.
from __future__ import annotations

import re

from PikiBot.API import N_, Texts

__all__ = ("N_", "PROBLEMS", "tr", "tr_count", "tr_problem")

tr = Texts(__name__)

PROBLEMS = {
    "forbidden": N_(
        "I cannot write in <#{channel}>. Give me the View Channel and Send Messages permissions there."
    ),
    "missing": N_("The channel does not exist anymore."),
    "rejected": N_(
        "Discord did not accept the message. Check the emoji and the image."
    ),
    "channel": N_("I cannot use that channel. Choose another one."),
    "deleted": N_("Its message was deleted."),
    "role": N_(
        "I did not give <@&{role}>, because it was deleted or can moderate the server."
    ),
    "roles": N_(
        "I could not give the roles. I need Manage Roles, and my role has to be above them."
    ),
}
"""What can go wrong in a giveaway. It is saved in English, which the dashboard also reads, and
translated when it is shown."""

_PATTERNS = {
    text: re.compile(
        re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>\\d+)", re.escape(text)), re.DOTALL
    )
    for text in PROBLEMS.values()
}


def tr_count(amount: int, one: str, many: str) -> str:
    """Write an amount, which replaces ``{n}`` in one of the two texts."""
    return tr(one if amount == 1 else many, n=f"{amount:,}")


def tr_problem(problem: str) -> str:
    """Translate a saved problem."""
    for text, pattern in _PATTERNS.items():
        if found := pattern.fullmatch(problem):
            return tr(text, **found.groupdict())
    return problem
