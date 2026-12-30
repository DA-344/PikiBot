"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from ..wrapper import HistoryEmpty, NoAvailableNode, NotConnected, QueueEmpty
from ..wrapper.player import NODE_ERRORS

NOTHING = "Nothing is playing. Start with `/music play`."

NOT_FOUND = "Nothing was found. Try with other words, or paste a link."


class Problem(Exception):
    """Something that the user can understand and fix. The message is shown to them."""


def explain(error: Exception) -> str | None:
    """What to tell the user about an error, or ``None`` if it was not expected."""
    match error:
        case Problem():
            return str(error)
        case NoAvailableNode():
            return "The music servers are not available right now. Try again in a minute."
        case NotConnected():
            return NOTHING
        case QueueEmpty():
            return "There are no more songs in the queue."
        case HistoryEmpty():
            return "There are no songs before this one."
    if isinstance(error, NODE_ERRORS):
        return "The music server did not answer. Try again in a moment."
    return None
