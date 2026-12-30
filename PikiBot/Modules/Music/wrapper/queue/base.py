"""
...
"""
from __future__ import annotations

from collections import Counter, deque
from collections.abc import Callable, Iterable, Iterator
from typing import Any, overload, override

import lavalink


class ReadableCollection:
    """Base class for read-only collection operations on a queue of lavalink.AudioTrack objects."""

    __slots__ = ("_items",)

    def __init__(self) -> None:
        self._items: deque[lavalink.AudioTrack] = deque()

    @override
    def __repr__(self) -> str:
        return f"<{self.__class__.__name__} size={len(self._items)}>"

    def __len__(self) -> int:
        return len(self._items)

    def __bool__(self) -> bool:
        return len(self._items) > 0

    def __iter__(self) -> Iterator[lavalink.AudioTrack]:
        return iter(self._items)

    def __contains__(self, item: object) -> bool:
        return item in self._items

    @overload
    def __getitem__(self, index: int) -> lavalink.AudioTrack:
        ...

    @overload
    def __getitem__(self, index: slice) -> list[lavalink.AudioTrack]:
        ...

    def __getitem__(self, index: int | slice) -> lavalink.AudioTrack | list[lavalink.AudioTrack]:
        if isinstance(index, int):
            return self._items[index]
        return list(self._items)[index]

    @property
    def count(self) -> int:
        """The number of items in the collection."""
        return len(self._items)

    @staticmethod
    def _as_track(value: object) -> lavalink.AudioTrack:
        if not isinstance(value, lavalink.AudioTrack):
            raise TypeError(f"Expected lavalink.AudioTrack, got {type(value).__name__}")
        return value


class MutableQueueBase(ReadableCollection):
    """Base class for mutable queue operations on a queue of lavalink.AudioTrack objects."""

    __slots__ = ()

    @overload
    def __setitem__(self, index: int, value: lavalink.AudioTrack) -> None:
        ...

    @overload
    def __setitem__(self, index: slice, value: Iterable[lavalink.AudioTrack]) -> None:
        ...

    def __setitem__(self, index: int | slice, value: lavalink.AudioTrack | Iterable[lavalink.AudioTrack]) -> None:
        items = list(self._items)
        if isinstance(index, slice):
            items[index] = [
                self._as_track(item)
                for item in value
            ]
        else:
            items[index] = self._as_track(value)
        self._items = deque(items)

    def _materialize(self, tracks: Iterable[lavalink.AudioTrack] | lavalink.AudioTrack, /, *, atomic: bool = True) -> list[lavalink.AudioTrack]:
        items = [tracks] if isinstance(tracks, lavalink.AudioTrack) else list(tracks)
        if not atomic:
            return [t for t in items if isinstance(t, lavalink.AudioTrack)]
        return [self._as_track(item) for item in items]

    def put(
        self,
        tracks: Iterable[lavalink.AudioTrack] | lavalink.AudioTrack,
        /, *,
        atomic: bool = True,
    ) -> int:
        """Adds one or more tracks to the end of the queue.

        Parameters
        ----------
        tracks: Iterable[:class:`lavalink.AudioTrack`] | :class:`lavalink.AudioTrack`
            The track(s) to add to the queue.
        atomic: :class:`bool`
            Whether to insert the items atomically. If ``True``, all items must be a valid
            :class:`lavalink.AudioTrack` or the operation will fail. If ``False``, invalid items
            will be skipped and only valid items will be added to the queue. Default is ``True``.
        """
        tracks = self._materialize(tracks, atomic=atomic)
        count = len(tracks)
        if count != 0:
            self._items.extend(tracks)
        return count

    def put_at(
        self,
        index: int,
        tracks: Iterable[lavalink.AudioTrack] | lavalink.AudioTrack,
        /, *,
        atomic: bool = True,
    ) -> int:
        """Adds one or more tracks to the queue at a specific index.

        Parameters
        ----------
        index: :class:`int`
            The index at which to insert the track(s).
        tracks: Iterable[:class:`lavalink.AudioTrack`] | :class:`lavalink.AudioTrack`
            The track(s) to add to the queue.
        atomic: :class:`bool`
            Whether to insert the items atomically. If ``True``, all items must be a valid
            :class:`lavalink.AudioTrack` or the operation will fail. If ``False``, invalid items
            will be skipped and only valid items will be added to the queue. Default is ``True``.
        """
        tracks = self._materialize(tracks, atomic=atomic)
        count = len(tracks)

        if count == 0:
            return 0

        items_length = len(self._items)

        if index < 0:
            index += items_length

        index = max(0, min(index, items_length))

        if count == 1:
            self._items.insert(index, tracks[0])
            return 1

        tail = items_length - index

        if index <= tail:  # insertion point is closer to (or equidistant from) the left
            self._items.rotate(-index)
            self._items.extendleft(reversed(tracks))
            self._items.rotate(index)
        else:
            self._items.rotate(tail)
            self._items.extend(tracks)
            self._items.rotate(-tail)
        return count

    @overload
    def remove(
        self,
        tracks: Iterable[lavalink.AudioTrack] | lavalink.AudioTrack,
        /, *,
        remove_all: bool = ...,
        key: None = ...,
    ) -> int:
        ...

    @overload
    def remove(
        self,
        tracks: object,
        /, *,
        remove_all: bool = ...,
        key: Callable[[lavalink.AudioTrack], Any],
    ) -> int:
        ...

    def remove(
        self,
        tracks: Any,
        /, *,
        remove_all: bool = True,
        key: Callable[[lavalink.AudioTrack], Any] | None = None,
    ) -> int:
        """Remove one or more tracks from the queue.

        Parameters
        ----------
        tracks: Any
            The track(s) to remove from the queue.
        remove_all: :class:`bool`
            Whether to remove all occurrences of the track(s). If ``True``, all occurrences will be removed.
            If ``False``, only the first occurrence will be removed. Default is ``True``.
        key: Callable[[:class:`lavalink.AudioTrack`], Any] | :data:`None`
            A function that takes a :class:`lavalink.AudioTrack` and returns a value to compare against.
            If ``None``, the track itself will be used for comparison. Default is ``None``.

        Returns
        -------
        :class:`int`
            The number of tracks removed from the queue.
        """
        to_remove = (
            self._materialize(tracks, atomic=False)
            if key is None
            else (
                list(tracks)
                if isinstance(tracks, Iterable)
                and not isinstance(tracks, (lavalink.AudioTrack, str, bytes))
                else [tracks]
            )
        )

        if not to_remove:
            return 0

        before = len(self._items)

        if key is None and remove_all:
            unwanted = set(to_remove)
            self._items = deque(item for item in self._items if item not in unwanted)
        elif key is None:
            counts = Counter(to_remove)
            items: deque[lavalink.AudioTrack] = deque()
            for track in self._items:
                if counts.get(track, 0) != 0:
                    counts.update({track: -1})
                else:
                    items.append(track)
            self._items = items
        elif remove_all:
            self._items = deque(item for item in self._items if key(item) not in to_remove)
        else:
            remaining = list(to_remove)
            items: deque[lavalink.AudioTrack] = deque()
            for track in self._items:
                track_key = key(track)
                if track_key in remaining:
                    remaining.remove(track_key)
                else:
                    items.append(track)
            self._items = items
        return before - len(self._items)

    def clear(self) -> None:
        """Remove all tracks from the queue."""
        self._items.clear()
