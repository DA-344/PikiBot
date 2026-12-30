"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344

Based on SonoLink, (c) Copyright 2026-present SonoLink Development Team, Apache License 2.0.
"""
from __future__ import annotations

import copy
import random
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from itertools import islice
from typing import Any

import lavalink

from ..enums import QueueMode, ShuffleMode
from ..errors import HistoryEmpty, QueueEmpty
from ..settings import HistorySettings
from ..snapshot import QueueSnapshot, TrackSnapshot
from .base import MutableQueueBase
from .history import History


class Queue(MutableQueueBase):
    """The tracks of a player: the next ones, the current one and the ones that were played.

    The tracks found by AutoPlay are kept apart, and only played when there are no others.
    """

    __slots__ = ("_autoplay_items", "_current_track", "_history", "mode", "shuffle_mode")

    def __init__(
        self,
        *,
        mode: QueueMode = QueueMode.NORMAL,
        history_settings: HistorySettings | None = None,
    ) -> None:
        super().__init__()
        self.mode = mode
        self.shuffle_mode = ShuffleMode.DEFAULT
        self._history = History(history_settings)
        self._current_track: lavalink.AudioTrack | None = None
        self._autoplay_items: deque[lavalink.AudioTrack] = deque()

    def __reversed__(self) -> Iterator[lavalink.AudioTrack]:
        return reversed(self._items)

    @property
    def current_track(self) -> lavalink.AudioTrack | None:
        """The track that is being played."""
        return self._current_track

    @property
    def history(self) -> History:
        """The tracks that were played."""
        return self._history

    @property
    def tracks(self) -> list[lavalink.AudioTrack]:
        """A copy of the next tracks, without the ones of AutoPlay."""
        return list(self._items)

    @property
    def autoplay_tracks(self) -> list[lavalink.AudioTrack]:
        """A copy of the tracks found by AutoPlay."""
        return list(self._autoplay_items)

    def total_duration(self, *, with_autoplay: bool = True) -> int | float:
        """Get the milliseconds of all tracks, including the current one.

        Streams are not counted. This is infinite if the queue is being repeated.
        """
        tracks = [*self._items]
        if with_autoplay:
            tracks.extend(self._autoplay_items)
        if self._current_track is not None:
            tracks.append(self._current_track)
        if tracks and self.mode is not QueueMode.NORMAL:
            return float("inf")
        return sum(track.duration for track in tracks if not track.is_stream)

    def duration_until(self, index: int) -> int:
        """Get the milliseconds of the tracks before an index. Streams are not counted."""
        length = len(self._items)
        if index < 0:
            index += length
        if not 0 <= index <= length:
            raise IndexError(f"Queue index {index} out of range [0, {length}]")
        return sum(
            track.duration
            for track in islice(self._items, index)
            if not track.is_stream
        )

    def _set_current(self, track: lavalink.AudioTrack | None) -> None:
        """Replace the current track, which is added to the history."""
        previous, self._current_track = self._current_track, track
        if previous is None or previous is track:
            return
        if self._history.enabled:
            self._history._push(previous)
        elif self.mode is QueueMode.LOOP_ALL:
            # There is no history to start over from.
            self._items.append(previous)

    def get(
        self,
        *,
        key: Callable[[lavalink.AudioTrack], Any] | None = None,
        repeat: bool = True,
    ) -> lavalink.AudioTrack:
        """Take the next track and make it the current one, following the modes of the queue.

        Parameters
        ----------
        key: Callable[[:class:`lavalink.AudioTrack`], Any] | :data:`None`
            Avoids the tracks with the same value as the current one, if there are others. For
            example, ``lambda track: track.author`` avoids playing the same artist twice.
        repeat: :class:`bool`
            Whether the ``LOOP`` mode returns the current track again.

        Raises
        ------
        QueueEmpty
            There is nothing left to play.
        """
        if repeat and self.mode is QueueMode.LOOP and self._current_track is not None:
            return self._current_track

        if self.mode is QueueMode.LOOP_ALL and not self._items:
            self._items.extend(self._history)
            self._history.clear()
            if self._current_track is not None:
                self._items.append(self._current_track)
                self._current_track = None

        if self._items:
            candidates: list[int] | range = range(len(self._items))
            if key is not None and self._current_track is not None:
                avoided = key(self._current_track)
                candidates = [
                    index
                    for index, track in enumerate(self._items)
                    if key(track) != avoided
                ] or candidates
            return self.pop_at(
                random.choice(candidates)
                if self.shuffle_mode is ShuffleMode.PERSISTENT
                else candidates[0]
            )

        if self._autoplay_items:
            track = self._autoplay_items.popleft()
            self._set_current(track)
            return track

        raise QueueEmpty("Queue is empty.")

    def pop_at(self, index: int) -> lavalink.AudioTrack:
        """Take the track at an index and make it the current one."""
        track = self.remove_at(index)
        self._set_current(track)
        return track

    def remove_at(self, index: int) -> lavalink.AudioTrack:
        """Remove the track at an index, without playing it."""
        if not self._items:
            raise QueueEmpty("Queue is empty.")
        track = self._items[index]
        del self._items[index]
        return track

    def previous(self) -> lavalink.AudioTrack:
        """Make the last track of the history the current one. The current one will be the next."""
        if not self._history:
            raise HistoryEmpty("History is empty.")
        if self._current_track is not None:
            self._items.appendleft(self._current_track)
        self._current_track = self._history._items.pop()
        return self._current_track

    def put_autoplay(self, tracks: Iterable[lavalink.AudioTrack] | lavalink.AudioTrack, /) -> int:
        """Add tracks that are only played when there are no others."""
        tracks = self._materialize(tracks)
        self._autoplay_items.extend(tracks)
        return len(tracks)

    def reverse(self) -> None:
        """Reverse the queue in place."""
        self._items.reverse()

    def sort(self, *, key: Callable[[lavalink.AudioTrack], Any], reverse: bool = False) -> None:
        """Sort the queue in place."""
        self._items = deque(sorted(self._items, key=key, reverse=reverse))

    def shuffle(self) -> None:
        """Shuffle the queue once. Use :attr:`shuffle_mode` to be able to undo it."""
        random.shuffle(self._items)

    def dedupe(self, *, key: Callable[[lavalink.AudioTrack], Any] = lambda track: track.identifier) -> int:
        """Remove the repeated tracks, keeping the first of each. Returns how many were removed."""
        before = len(self._items)
        unique: dict[Any, lavalink.AudioTrack] = {}
        for track in self._items:
            unique.setdefault(key(track), track)
        self._items = deque(unique.values())
        return before - len(self._items)

    def move(self, old: int, new: int) -> lavalink.AudioTrack:
        """Move a track to another index."""
        length = len(self._items)
        old, new = (index + length if index < 0 else index for index in (old, new))
        if not (0 <= old < length and 0 <= new < length):
            raise IndexError(f"Queue index out of range [0, {length})")
        track = self.remove_at(old)
        self._items.insert(new, track)
        return track

    def swap(self, first: int, second: int) -> None:
        """Swap two tracks."""
        items = self._items
        items[first], items[second] = items[second], items[first]

    def create_snapshot(self) -> QueueSnapshot:
        """Get the state of the queue, without the current track."""
        return QueueSnapshot(
            mode=self.mode,
            shuffle_mode=self.shuffle_mode,
            items=TrackSnapshot.of_many(self._items),
            autoplay=TrackSnapshot.of_many(self._autoplay_items),
            history=TrackSnapshot.of_many(self._history),
            history_settings=copy.copy(self._history._settings),
        )

    def load_snapshot(self, snapshot: QueueSnapshot) -> None:
        """Replace everything except the current track with the state of another queue."""
        self.mode = snapshot.mode
        self.shuffle_mode = snapshot.shuffle_mode
        self._items = deque(item.to_track() for item in snapshot.items)
        self._autoplay_items = deque(item.to_track() for item in snapshot.autoplay)
        self._history = History(copy.copy(snapshot.history_settings))
        self._history._items.extend(item.to_track() for item in snapshot.history)

    def reset(self) -> None:
        """Remove everything, including the history, and restore the modes."""
        self.clear()
        self._autoplay_items.clear()
        self._history.clear()
        self._current_track = None
        self.mode = QueueMode.NORMAL
        self.shuffle_mode = ShuffleMode.DEFAULT
