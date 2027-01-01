"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import logging
from time import monotonic
from typing import TYPE_CHECKING, Protocol

from .cache import GuildCache
from .database import Database

if TYPE_CHECKING:
    import rcrd

    from .bot import PikiBot

__all__ = ("GuildLanguages",)

_log = logging.getLogger(__name__)
_RETRY = 15


class _Source(Protocol):
    async def language(self, guild_id: int, /) -> str | None: ...


class GuildLanguages:
    """The language that each server chose, available as :attr:`PikiBot.languages`.

    The Dashboard module stores them. Servers that did not choose one use the one they have in
    Discord, and the default one of the bot if it is not known.
    """

    def __init__(self, bot: PikiBot) -> None:
        self._bot = bot
        # A server is only read when someone uses a command, a button or a form in it.
        self._cache: GuildCache[str | None] | None = None
        # The last one that was read, for what cannot wait for the database.
        self._last: dict[int, str] = {}
        self._retry_at = 0.0

    async def get(self, guild_id: int | None) -> str | None:
        """The language that a server chose, or ``None`` if it did not choose one.

        It is only read from the database the first time and after a change.
        """
        if guild_id is None or self._cache is None or not Database.is_initialized():
            return None
        if monotonic() < self._retry_at:
            return self.chosen(guild_id)
        try:
            found = await self._cache.get(guild_id)
        except Exception:
            _log.exception("Could not read the language of guild %s", guild_id)
            self._retry_at = monotonic() + _RETRY
            return self.chosen(guild_id)
        if found:
            self._last[guild_id] = found
        else:
            self._last.pop(guild_id, None)
        return found or None

    def chosen(self, guild_id: int | None) -> str | None:
        """What :meth:`get` returned the last time, without waiting.

        It is always read before running commands, buttons and forms, so :attr:`Context.locale` can
        use it.
        """
        return None if guild_id is None else self._last.get(guild_id)

    def of_interaction(self, interaction: rcrd.Interaction) -> str:
        """The language to answer an interaction in, without waiting, like :meth:`chosen`.

        In direct messages, it is the one of the user.
        """
        return (
            self.chosen(interaction.guild_id)
            or interaction.guild_locale
            or interaction.locale
            or self._bot.default_locale
        )

    async def resolve(self, guild_id: int | None) -> str:
        """The language to use in a server: the chosen one, the one in Discord, or the default."""
        if chosen := await self.get(guild_id):
            return chosen
        cache = self._bot.cache
        guild = cache.guild(guild_id) if cache and guild_id is not None else None
        found = guild.preferred_locale if guild is not None else None
        return found or self._bot.default_locale

    def attach(self, source: _Source | None) -> None:
        """Set what stores them. Only for the Dashboard module."""
        if self._cache is not None:
            self._cache.detach()
            self._cache = None
        self._last.clear()
        if source is not None:
            self._cache = GuildCache("settings", source.language, maxsize=None)
