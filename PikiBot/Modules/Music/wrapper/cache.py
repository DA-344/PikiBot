"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344

Based on SonoLink, (c) Copyright 2026-present SonoLink Development Team, Apache License 2.0.
"""
from __future__ import annotations

from collections import OrderedDict

from .settings import CacheSettings


class SLRUCache[K, V]:
    """A segmented LRU cache.

    New entries start in probation, and are protected when they are read again. Entries are evicted
    from probation, so many searches that are done once do not remove the popular ones.
    """

    __slots__ = ("_probation", "_protected", "_settings")

    def __init__(self, settings: CacheSettings | None = None) -> None:
        self._settings = settings or CacheSettings()
        self._probation: OrderedDict[K, V] = OrderedDict()
        self._protected: OrderedDict[K, V] = OrderedDict()

    def __repr__(self) -> str:
        return f"<SLRUCache entries={len(self)} max_items={self._settings.max_items}>"

    def __len__(self) -> int:
        return len(self._probation) + len(self._protected)

    def get(self, key: K) -> V | None:
        """Get a value, and protect it. Returns ``None`` if it is not cached."""
        if not self._settings.enabled:
            return None

        if key in self._protected:
            self._protected.move_to_end(key)
            return self._protected[key]

        if key not in self._probation:
            return None

        value = self._protected[key] = self._probation.pop(key)

        # At most 80% is protected. The oldest entry gets another chance in probation.
        if len(self._protected) > self._settings.max_items * 4 // 5:
            old_key, old_value = self._protected.popitem(last=False)
            self._probation[old_key] = old_value

        return value

    def put(self, key: K, value: V) -> None:
        """Store a value. This does not protect it."""
        if not self._settings.enabled or self._settings.max_items <= 0:
            return

        if key in self._protected:
            self._protected[key] = value
            self._protected.move_to_end(key)
            return

        self._probation[key] = value
        self._probation.move_to_end(key)

        if len(self) > self._settings.max_items:
            self._probation.popitem(last=False)

    def clear(self) -> None:
        """Remove every entry."""
        self._probation.clear()
        self._protected.clear()
