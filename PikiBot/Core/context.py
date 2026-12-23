"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, overload

import rcrd

from .database import Database

if TYPE_CHECKING:
    from .bot import PikiBot  # noqa: F401

_log = logging.getLogger(__name__)

__all__ = ("Context",)


class Context(rcrd.Context["PikiBot"]):
    """Command invocation context with PikiBot-specific helpers.

    Attributes
    ----------
    database: :class:`type`[:class:`Database`]
        Database facade belonging to the current bot.

    Notes
    -----
    :meth:`translate` uses the bot's translator and accepts a catalog locale and
    optional gettext domain.
    """

    @property
    def database(self) -> type[Database]:
        """Returns the database instance associated with the bot."""
        return self.client.database

    @property
    def author(self) -> rcrd.User:
        """The user who used the command."""
        author = super().author
        if author is None:
            raise RuntimeError("the context does not have an author")
        return author

    @property
    def guild_locale(self) -> str | None:
        """The preferred locale of the guild, if the command was used in one and it is known."""
        if self.interaction is not None:
            return self.interaction.guild_locale
        guild = self.message.guild if self.message is not None else None
        return guild.preferred_locale if guild is not None else None

    @overload
    async def translate(
        self, object: str, target: str, *, domain: str | None = None
    ) -> str: ...

    @overload
    async def translate(
        self, object: rcrd.Embed, target: str, *, domain: str | None = None
    ) -> rcrd.Embed: ...

    @overload
    async def translate[C: rcrd.Component](
        self, object: C, target: str, *, domain: str | None = None
    ) -> C: ...

    @overload
    async def translate[C: rcrd.Component](
        self, object: Sequence[C], target: str, *, domain: str | None = None
    ) -> list[C]: ...

    async def translate(
        self, object: Any, target: str, *, domain: str | None = None
    ) -> Any:
        """Translate a text to a target language.

        This is done by using the I18N loaded translations from the bot and gettext.

        Parameters
        ----------
        object: Any
            The object to translate: a string, an embed, a component, or a list of components.
        target: :class:`str`
            The target language for the translation.
        domain: :class:`str` | :data:`None`
            The catalog domain. If omitted, the translator's default domain is used.

        Returns
        -------
        Any
            The translated object.
        """
        if not self.client.translator:
            _log.warning("Translator is not available")
            return object
        return await self.client.translator.translate_object(
            object, target, domain=domain
        )
