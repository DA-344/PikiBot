"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from time import monotonic
from typing import TYPE_CHECKING, Any, Protocol

import rcrd
from async_lru import alru_cache
from rcrd import commands

from .database import Database
from .events import DatabaseEvent

if TYPE_CHECKING:
    from .bot import PikiBot

__all__ = ("ModuleDisabled", "ModuleSwitches", "ignores_switch")

_log = logging.getLogger(__name__)
_EXTENSION = re.compile(r"PikiBot\.((?:Modules|Plugins)\.[^.]+)(?:\.|$)")
# The events of the database keep the cache up to date. This is for when they are not used.
_TTL = 600
_RETRY = 15


class ModuleDisabled(commands.UsageError):
    """The exception raised when a command belongs to a module that is turned off in the server."""

    def __init__(self, name: str) -> None:
        super().__init__(
            f"{name} is turned off in this server. "
            "Whoever manages the server can turn it on in the dashboard."
        )
        self.name = name
        """:class:`str`: The name of the module or plugin."""


def ignores_switch[F: Callable[..., Any]](func: F) -> F:
    """Make a listener receive events even from the servers where its module is turned off.

    It has to go below the decorator of rcrd, and the listener has to check
    :meth:`ModuleSwitches.is_enabled` by itself for whatever should stop.
    """
    vars(func)["__piki_ignores_switch__"] = True
    return func


def extension_key(module: str | None) -> str | None:
    """The folder of the extension that a Python module is part of, such as ``Modules.Support``."""
    found = _EXTENSION.match(module or "")
    return found[1] if found is not None else None


def owner_of(callback: Any, bundle: rcrd.Bundle | None = None) -> str | None:
    """The Python module that a callback belongs to, or ``None`` if it cannot be turned off."""
    if getattr(callback, "__piki_ignores_switch__", False):
        return None
    if bundle is None:
        owner = getattr(callback, "__self__", None)
        bundle = owner if isinstance(owner, rcrd.Bundle) else None
    # A bundle can inherit its listeners from another extension.
    module = getattr(callback, "__module__", None)
    return type(bundle).__module__ if bundle is not None else module


def guild_of(payload: Any) -> int | None:
    """The server where an event happened."""
    if isinstance(payload, rcrd.GuildCreate):
        return payload.guild.id
    if isinstance(payload, (rcrd.Guild, rcrd.UnavailableGuild)):
        return payload.id
    return getattr(payload, "guild_id", None)


class _Source(Protocol):
    async def disabled_modules(self, guild_id: int, /) -> frozenset[str]: ...

    async def disabled_guilds(self, module: str, /) -> frozenset[int]: ...

    def publish(self) -> None: ...


class ModuleSwitches:
    """Which modules and plugins each server has turned off, available as :attr:`PikiBot.switches`.

    The commands, listeners, buttons and forms of a module that is off are not run, and modules do
    not have to do anything for it. Only what they do by themselves, such as a loop, has to be
    checked with :meth:`is_enabled` or :meth:`disabled_guilds`.

    The Dashboard module stores them. Without it, everything is on.
    """

    def __init__(self, bot: PikiBot) -> None:
        self._bot = bot
        self._source: _Source | None = None
        self._unsubscribe: Callable[[], None] | None = None
        self._retry_at = 0.0
        # A server is only read when something happens in it.
        self._disabled = alru_cache(maxsize=None, ttl=_TTL)(self._load)

    async def _load(self, guild_id: int) -> frozenset[str]:
        if self._source is None:
            return frozenset()
        return await self._source.disabled_modules(guild_id)

    async def is_enabled(self, guild_id: int | None, module: str) -> bool:
        """Whether a module or plugin is on in a server.

        It is only read from the database the first time and after a change.

        Parameters
        ----------
        guild_id: :class:`int` | :data:`None`
            The ID of the server. Everything is on outside of servers.
        module: :class:`str`
            The import name of any file of the extension, such as ``__name__``.
        """
        key = extension_key(module)
        if (
            guild_id is None
            or key is None
            or self._source is None
            or not Database.is_initialized()
            or monotonic() < self._retry_at
        ):
            return True
        try:
            disabled = await self._disabled(guild_id)
        except Exception:
            # If the database does not work, modules will find out by themselves.
            _log.exception(
                "Could not read the modules that guild %s turned off", guild_id
            )
            self._retry_at = monotonic() + _RETRY
            return True
        return key not in disabled or self._is_always_enabled(key)

    async def disabled_guilds(self, module: str) -> frozenset[int]:
        """The servers where a module or plugin is off, for loops that work in all of them.

        This is always read from the database.
        """
        key = extension_key(module)
        if key is None or self._source is None or self._is_always_enabled(key):
            return frozenset()
        return await self._source.disabled_guilds(key)

    def _is_always_enabled(self, key: str) -> bool:
        return any(
            extension.key == key and extension.info.always_enabled
            for extension in self._bot.extensions
        )

    def title(self, module: str) -> str:
        """The name of the extension that a Python module is part of."""
        key = extension_key(module) or module
        for extension in self._bot.extensions:
            if extension.key == key:
                return extension.info.name
        return key.rpartition(".")[2]

    def attach(self, source: _Source | None) -> None:
        """Set what stores them. Only for the Dashboard module."""
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        self._source = source
        self._disabled.cache_clear()
        if source is not None:
            self._unsubscribe = Database.events.subscribe("modules", self._on_change)

    def _on_change(self, event: DatabaseEvent) -> None:
        if event.guild_id is None:
            self._disabled.cache_clear()
        else:
            self._disabled.cache_invalidate(event.guild_id)

    def extensions_changed(self) -> None:
        """Tell the dashboard that an extension was loaded or unloaded."""
        if self._source is not None:
            self._source.publish()
