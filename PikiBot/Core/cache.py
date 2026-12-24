"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from async_lru import alru_cache

from .database import Database
from .events import DatabaseEvent

__all__ = ("GuildCache",)


class GuildCache[T]:
    """Something of each server that is read from the database only when it is needed.

    It is read again after the database says that it changed, even if it was the dashboard who
    changed it. If several tasks need the same server at once, it is only read once.

    This is for small things that are needed often, such as the settings that every message
    checks. Anything big, or that is only needed when someone asks for it, should just be read from
    the database.

    Parameters
    ----------
    topic: :class:`str`
        The topic of the database events that says when it changes.
    load: Callable[[:class:`int`], Awaitable[T]]
        The coroutine function that reads it, given the ID of the server. Its errors are raised by
        :meth:`get`, and are not kept.
    maxsize: :class:`int` | :data:`None`
        How many servers are kept. The ones that were not used for the longest time are forgotten.
    ttl: :class:`float`
        For how many seconds it is kept. This is for when the database events are not used.

    Examples
    --------
    Keeping the settings of a plugin ::

        self.settings = GuildCache("my_plugin", store.load_settings)
        settings = await self.settings.get(guild_id)
        ...
        await self.settings.close()  # in the teardown
    """

    def __init__(
        self,
        topic: str,
        load: Callable[[int], Awaitable[T]],
        *,
        maxsize: int | None = 256,
        ttl: float = 600,
    ) -> None:
        async def read(guild_id: int) -> T:
            return await load(guild_id)

        # It does not keep what was being read when it was invalidated, which could be old.
        self._values = alru_cache(maxsize=maxsize, ttl=ttl)(read)
        self._unsubscribe = Database.events.subscribe(topic, self._on_change)

    @property
    def size(self) -> int:
        """:class:`int`: How many servers are in memory."""
        return self._values.cache_info().currsize

    async def get(self, guild_id: int) -> T:
        """What a server has. Do not change it, because everyone gets the same object."""
        return await self._values(guild_id)

    def invalidate(self, guild_id: int) -> None:
        """Read a server again the next time.

        The database events already do this. Use it after saving something, to not depend on when
        the event arrives.
        """
        self._values.cache_invalidate(guild_id)

    def clear(self) -> None:
        """Read every server again the next time."""
        self._values.cache_clear()

    def detach(self) -> None:
        """Forget everything and stop listening to the database events."""
        self._unsubscribe()
        self.clear()

    async def close(self) -> None:
        """Do the same as :meth:`detach`, and cancel what is being read. It cannot be used again."""
        self._unsubscribe()
        await self._values.cache_close()
        self.clear()

    def _on_change(self, event: DatabaseEvent) -> None:
        if event.guild_id is None:
            self.clear()
        else:
            self.invalidate(event.guild_id)
