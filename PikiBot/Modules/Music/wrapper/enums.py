"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344

Based on SonoLink, (c) Copyright 2026-present SonoLink Development Team, Apache License 2.0.
"""
from __future__ import annotations

from enum import StrEnum


class QueueMode(StrEnum):
    """What the queue does with the tracks that were played."""

    NORMAL = "normal"
    """Every track is played once."""
    LOOP = "loop"
    """The current track is repeated until another one is played."""
    LOOP_ALL = "loop_all"
    """The queue starts over when it is empty."""


class ShuffleMode(StrEnum):
    """How the next track is chosen. The order of the queue does not change."""

    DEFAULT = "default"
    PERSISTENT = "persistent"


class AutoPlayMode(StrEnum):
    """What the player does when there is nothing left to play."""

    ENABLED = "enabled"
    """Several related tracks are found and staged."""
    PARTIAL = "partial"
    """Only the next related track is found."""
    DISABLED = "disabled"


class InactivityMode(StrEnum):
    """Who has to be in the voice channel for the player to stay."""

    ALL_BOTS = "all_bots"
    """Somebody who is not a bot."""
    ONLY_SELF = "only_self"
    """Anybody else."""
    IGNORED_USERS = "ignored_users"
    """One of the users in the settings."""


class SearchProvider(StrEnum):
    """Where related tracks are found."""

    YOUTUBE = "https://www.youtube.com/watch?v={identifier}&list=RD{identifier}"
    SPOTIFY = "sprec:{identifier}"
    DEEZER = "dzrec:{identifier}"
