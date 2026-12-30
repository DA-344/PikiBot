"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import lavalink

if TYPE_CHECKING:
    from .player import Player


class PlayerRestoredEvent(lavalink.Event):
    """A player continued from a snapshot."""

    def __init__(self, player: Player) -> None:
        self.player = player


class TrackSkippedEvent(lavalink.Event):
    """A track could not be played in any node, so the player continues with the next one."""

    def __init__(self, player: Player, track: lavalink.AudioTrack) -> None:
        self.player = player
        self.track = track


class PlayerClosedEvent(lavalink.Event):
    """A player was destroyed, so it does not have its state anymore."""

    def __init__(self, guild_id: int, panel: tuple[int, int] | None) -> None:
        self.guild_id = guild_id
        self.panel = panel
