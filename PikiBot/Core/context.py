"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, overload

import rcrd

from .database import Database

if TYPE_CHECKING:
    from .bot import PikiBot  # noqa: F401

__all__ = ("Context",)


class Context(rcrd.Context["PikiBot"]):
    """Command invocation context with PikiBot-specific helpers.

    Attributes
    ----------
    database: :class:`type`[:class:`Database`]
        Database facade belonging to the current bot.

    Notes
    -----
    :meth:`translate` uses the translations of the module or plugin that the command comes from, in
    the language of the server.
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
        """The language of the guild in Discord, if the command was used in one and it is known.

        This is not what it chose in the dashboard. Use :attr:`locale` to answer.
        """
        if self.interaction is not None:
            return self.interaction.guild_locale
        guild = self.message.guild if self.message is not None else None
        return guild.preferred_locale if guild is not None else None

    @property
    def locale(self) -> str:
        """The language to answer in.

        It is the one that the server chose in the dashboard, then the one it has in Discord. In
        direct messages it is the one of the user, if it is known. Otherwise it is the default one.
        """
        languages = self.client.languages
        if self.interaction is not None:
            return languages.of_interaction(self.interaction)
        found = languages.chosen(self.guild_id) or self.guild_locale
        return found or self.client.default_locale

    @overload
    async def translate(
        self, object: str, target: str | None = None, *, domain: str | None = None
    ) -> str: ...

    @overload
    async def translate(
        self,
        object: rcrd.Embed,
        target: str | None = None,
        *,
        domain: str | None = None,
    ) -> rcrd.Embed: ...

    @overload
    async def translate[C: rcrd.Component](
        self, object: C, target: str | None = None, *, domain: str | None = None
    ) -> C: ...

    @overload
    async def translate[C: rcrd.Component](
        self,
        object: Sequence[C],
        target: str | None = None,
        *,
        domain: str | None = None,
    ) -> list[C]: ...

    async def translate(
        self, object: Any, target: str | None = None, *, domain: str | None = None
    ) -> Any:
        """Translate a text with the translations of the extension that the command comes from.

        The ones of the bot are used if the extension does not have its own::

            await ctx.respond(await ctx.translate("The queue is empty"))

        Parameters
        ----------
        object: Any
            The object to translate: a string, an embed, a component, or a list of components.
        target: :class:`str` | :data:`None`
            The target language for the translation. Defaults to :attr:`locale`.
        domain: :class:`str` | :data:`None`
            The catalog. If omitted, the one set in ``extension.yml`` is used.

        Returns
        -------
        Any
            The translated object.
        """
        return await self.client.translate(
            object,
            getattr(self._command, "extension_key", None),
            locale=target or self.locale,
            domain=domain,
        )
