"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""
from .client import (
    Connectable,
    LavalinkClient,
    VoiceClient,
    get_client,
    node_penalty,
    set_client,
)
from .enums import AutoPlayMode, InactivityMode, QueueMode, SearchProvider, ShuffleMode
from .errors import HistoryEmpty, MusicError, NoAvailableNode, NotConnected, QueueEmpty
from .events import PlayerClosedEvent, PlayerRestoredEvent, TrackSkippedEvent
from .player import Player
from .queue import History, Queue
from .settings import (
    AutoPlaySettings,
    CacheSettings,
    HistorySettings,
    InactivitySettings,
)
from .snapshot import PlaybackSnapshot, PlayerSnapshot, QueueSnapshot, TrackSnapshot

__all__ = (
    "AutoPlayMode",
    "AutoPlaySettings",
    "CacheSettings",
    "Connectable",
    "History",
    "HistoryEmpty",
    "HistorySettings",
    "InactivityMode",
    "InactivitySettings",
    "LavalinkClient",
    "MusicError",
    "NoAvailableNode",
    "NotConnected",
    "PlaybackSnapshot",
    "Player",
    "PlayerClosedEvent",
    "PlayerRestoredEvent",
    "PlayerSnapshot",
    "Queue",
    "QueueEmpty",
    "QueueMode",
    "QueueSnapshot",
    "SearchProvider",
    "ShuffleMode",
    "TrackSkippedEvent",
    "TrackSnapshot",
    "VoiceClient",
    "get_client",
    "node_penalty",
    "set_client",
)
