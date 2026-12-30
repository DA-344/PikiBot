"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344

Based on SonoLink, (c) Copyright 2026-present SonoLink Development Team, Apache License 2.0.
"""
from __future__ import annotations

import copy
import logging
from collections.abc import Iterable
from typing import Any, Self

import lavalink
import msgspec

from .enums import QueueMode, ShuffleMode
from .settings import AutoPlaySettings, HistorySettings, InactivitySettings

# Every field that is added later needs a default, as the bot can be updated between storing a
# snapshot and loading it.

_log = logging.getLogger(__name__)


def _is_encodable(value: object) -> bool:
    try:
        msgspec.json.encode(value)
    except (TypeError, ValueError, msgspec.MsgspecError):
        return False
    return True


class TrackSnapshot(msgspec.Struct, omit_defaults=True):
    """A track, with what was added to it, such as who requested it."""

    data: dict[str, Any]
    extra: dict[str, Any] = {}

    @classmethod
    def of(cls, track: lavalink.AudioTrack) -> Self:
        """Create the snapshot of a track. The extras that cannot be stored are left out."""
        return cls(
            {**track.raw, "encoded": track.track, "userData": track.user_data},
            {key: value for key, value in track.extra.items() if _is_encodable(value)},
        )

    @classmethod
    def of_many(cls, tracks: Iterable[lavalink.AudioTrack]) -> list[Self]:
        """Create the snapshots of several tracks."""
        return [cls.of(track) for track in tracks]

    def to_track(self) -> lavalink.AudioTrack:
        """Create the track again."""
        return lavalink.AudioTrack(self.data, **{"requester": 0, **self.extra})


def _filter_classes(base: type[Any] = lavalink.Filter) -> dict[str, type[Any]]:
    found: dict[str, type[Any]] = {}
    for cls in base.__subclasses__():
        found |= {cls.__name__: cls, **_filter_classes(cls)}
    return found


class FilterSnapshot(msgspec.Struct, omit_defaults=True):
    """An audio filter."""

    name: str
    values: Any
    is_plugin: bool = False

    @classmethod
    def of(cls, item: lavalink.Filter[Any]) -> Self:
        """Create the snapshot of a filter."""
        return cls(type(item).__name__, copy.deepcopy(item.values), item.plugin_filter)

    def to_filter(self) -> lavalink.Filter[Any] | None:
        """Create the filter again, or return ``None`` if its class does not exist anymore."""
        cls = _filter_classes().get(self.name)
        if cls is None:
            _log.warning("The filter %r does not exist, so it is not applied", self.name)
            return None
        # Each class has its own parameters, but all of them only keep these attributes.
        item = cls.__new__(cls)
        item.values, item.plugin_filter = self.values, self.is_plugin
        return item


class PlaybackSnapshot(msgspec.Struct, kw_only=True, omit_defaults=True):
    """What a node needs to continue playing. This is all that changes nodes in a migration."""

    track: TrackSnapshot | None = None
    position: int = 0
    end_time: int | None = None
    volume: int = 100
    paused: bool = False
    filters: list[FilterSnapshot] = []

    def to_filters(self) -> list[lavalink.Filter[Any]]:
        """Create the filters again."""
        return [found for item in self.filters if (found := item.to_filter()) is not None]

    def to_options(self) -> dict[str, Any]:
        """Get the options for :meth:`lavalink.Node.update_player`."""
        options: dict[str, Any] = {
            "volume": self.volume,
            "paused": self.paused,
            "filters": self.to_filters(),
        }
        if self.track is not None:
            track = self.track.to_track()
            options["encoded_track"] = track.track
            if track.user_data:
                options["user_data"] = track.user_data
            if track.is_seekable and not track.is_stream:
                options["position"] = self.position
            if self.end_time is not None:
                options["end_time"] = self.end_time
        return options


class QueueSnapshot(msgspec.Struct, kw_only=True, omit_defaults=True):
    """The queue, except the current track."""

    mode: QueueMode = QueueMode.NORMAL
    shuffle_mode: ShuffleMode = ShuffleMode.DEFAULT
    items: list[TrackSnapshot] = []
    autoplay: list[TrackSnapshot] = []
    history: list[TrackSnapshot] = []
    history_settings: HistorySettings = msgspec.field(default_factory=HistorySettings)


class PlayerSnapshot(msgspec.Struct, kw_only=True, omit_defaults=True):
    """Everything needed to create the same player again, also in another process.

    It does not have the voice session, because Discord ends it when the bot disconnects. The bot
    has to join the channel again.
    """

    channel_id: int
    self_mute: bool = False
    self_deaf: bool = False
    playback: PlaybackSnapshot
    queue: QueueSnapshot
    autoplay_settings: AutoPlaySettings = msgspec.field(default_factory=AutoPlaySettings)
    inactivity_settings: InactivitySettings = msgspec.field(default_factory=InactivitySettings)
    seeds: set[str] = set()
    panel: tuple[int, int] | None = None
    """The channel and the message of the panel, to continue updating it."""

    def encode(self) -> bytes:
        """Convert the snapshot to JSON."""
        return msgspec.json.encode(self)

    @classmethod
    def decode(cls, data: bytes) -> Self:
        """Read a snapshot from JSON.

        Raises
        ------
        msgspec.DecodeError
            It is not valid, for example because it is from an incompatible version.
        """
        return msgspec.json.decode(data, type=cls)
