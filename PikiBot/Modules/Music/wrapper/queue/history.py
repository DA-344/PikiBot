"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344

Based on SonoLink, (c) Copyright 2026-present SonoLink Development Team, Apache License 2.0.
"""
from __future__ import annotations

from collections import deque

import lavalink

from ..settings import HistorySettings
from .base import ReadableCollection


class History(ReadableCollection):
    """The tracks that were played, from oldest to newest. Only the queue adds tracks to it."""

    __slots__ = ("_settings",)

    def __init__(self, settings: HistorySettings | None = None) -> None:
        super().__init__()
        self._settings = settings or HistorySettings()
        self._items: deque[lavalink.AudioTrack] = deque(maxlen=self._settings.max_items)

    @property
    def enabled(self) -> bool:
        """Whether tracks are added to the history."""
        return self._settings.enabled

    def clear(self) -> None:
        """Remove all tracks from the history."""
        self._items.clear()

    def _push(self, track: lavalink.AudioTrack) -> None:
        if self._settings.enabled:
            self._items.append(track)
