"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344

Based on SonoLink, (c) Copyright 2026-present SonoLink Development Team, Apache License 2.0.
"""
from __future__ import annotations


class MusicError(Exception):
    """The base class of the exceptions of the wrapper."""


class QueueEmpty(MusicError):
    """There are no tracks left in the queue."""


class HistoryEmpty(MusicError):
    """There are no tracks in the history."""


class NoAvailableNode(MusicError, RuntimeError):
    """None of the Lavalink nodes is connected."""


class NotConnected(MusicError, RuntimeError):
    """There is no player in the server, or the module is not loaded."""
