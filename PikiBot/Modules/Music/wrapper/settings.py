"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344

Based on SonoLink, (c) Copyright 2026-present SonoLink Development Team, Apache License 2.0.
"""
from __future__ import annotations

import msgspec

from .enums import AutoPlayMode, InactivityMode, SearchProvider

# These are structs so that the settings of a server can be stored and validated with msgspec.


class CacheSettings(msgspec.Struct, kw_only=True):
    """Settings of the cache of search results."""

    enabled: bool = True
    max_items: int = 1000


class HistorySettings(msgspec.Struct, kw_only=True):
    """Settings of the tracks that were played."""

    enabled: bool = True
    max_items: int | None = None


class AutoPlaySettings(msgspec.Struct, kw_only=True):
    """Settings of the related tracks that are played when the queue is empty."""

    mode: AutoPlayMode = AutoPlayMode.DISABLED
    provider: SearchProvider | None = None
    """Where to search. By default, it depends on the source of the last track."""
    discovery_count: int = 10
    max_seeds: int = 100
    """How many tracks are remembered to not play them again."""


class InactivitySettings(msgspec.Struct, kw_only=True):
    """Settings of when the player leaves the channel."""

    timeout: float | None = 300
    """The seconds to wait before leaving, or ``None`` to stay forever."""
    mode: InactivityMode = InactivityMode.ALL_BOTS
    user_ids: set[int] = msgspec.field(default_factory=set)
