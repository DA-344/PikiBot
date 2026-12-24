"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from inspect import isawaitable
from time import monotonic
from typing import Any, Protocol

import rcrd
from async_lru import alru_cache
from rcrd.client import Prefix

from .database import Database
from .events import DatabaseEvent

__all__ = ("GuildPrefixes",)

_log = logging.getLogger(__name__)
# The events of the database keep the cache up to date. This is for when they are not used.
_TTL = 600
_RETRY = 15


class _Source(Protocol):
    async def prefix(self, guild_id: int, /) -> str | None: ...


class GuildPrefixes:
    """The prefix that each server chose, available as :attr:`PikiBot.prefixes`.

    The Dashboard module stores them. Servers that did not choose one, and direct messages, use the
    one given to the bot.
    """

    def __init__(self, default: Prefix) -> None:
        self.default: Prefix = default
        """The prefix given to the bot."""
        self._source: _Source | None = None
        self._unsubscribe: Callable[[], None] | None = None
        self._retry_at = 0.0
        # A server is only read when something is written in it.
        self._chosen = alru_cache(maxsize=None, ttl=_TTL)(self._load)

    async def _load(self, guild_id: int) -> str | None:
        return None if self._source is None else await self._source.prefix(guild_id)

    async def get(self, guild_id: int | None) -> str | None:
        """The prefix that a server chose, or ``None`` if it uses the default one.

        It is only read from the database the first time and after a change.
        """
        if (
            guild_id is None
            or self._source is None
            or not Database.is_initialized()
            or monotonic() < self._retry_at
        ):
            return None
        try:
            # An empty one would turn every message into a command.
            return await self._chosen(guild_id) or None
        except Exception:
            _log.exception("Could not read the prefix of guild %s", guild_id)
            self._retry_at = monotonic() + _RETRY
            return None

    async def resolve(self, message: rcrd.Message) -> Any:
        """The prefix, or prefixes, that work for a message."""
        chosen = await self.get(message.guild_id)
        if chosen is not None:
            return chosen
        default: Any = self.default
        if callable(default):
            default = default(message)
            if isawaitable(default):
                default = await default
        return default

    @property
    def default_text(self) -> str:
        """The default prefix to show to people. It is empty if it depends on the message."""
        default: Any = self.default
        if default is None or callable(default):
            return ""
        return default if isinstance(default, str) else next(iter(default), "")

    async def shown(self, guild_id: int | None) -> str:
        """The prefix to show to people in a server."""
        return await self.get(guild_id) or self.default_text

    def attach(self, source: _Source | None) -> None:
        """Set what stores them. Only for the Dashboard module."""
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        self._source = source
        self._chosen.cache_clear()
        if source is not None:
            self._unsubscribe = Database.events.subscribe("settings", self._on_change)

    def _on_change(self, event: DatabaseEvent) -> None:
        if event.guild_id is None:
            self._chosen.cache_clear()
        else:
            self._chosen.cache_invalidate(event.guild_id)
