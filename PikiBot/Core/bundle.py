"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import rcrd

from .command import LocalizableMixin

if TYPE_CHECKING:
    from .context import Context

__all__ = ("PikiBundle",)


class PikiBundle(LocalizableMixin, rcrd.Bundle):
    """An rcrd Bundle whose name and description can be localized in help output.

    Parameters
    ----------
    name: :class:`str` | :data:`None`
        Name shown in help output. Defaults to the name of the class.
    description: :class:`str` | :data:`None`
        Description shown in help output. Defaults to the docstring of the class.
    localize: :class:`bool`
        Whether to translate this bundle's name and description. By default, this is what the
        ``locales`` of its ``extension.yml`` say, or whether the bot uses i18n if it has none.
    user_locale: :class:`Callable`[[:class:`~.Context`], :class:`str`] | :data:`None`
        Optional callback that chooses the catalog for a help invocation. Otherwise,
        the interaction locale or the one of the server is used.
    localization_domain: :class:`str` | :data:`None`
        Translation catalog domain for the bundle metadata. If omitted, the ``catalog`` of its
        ``extension.yml`` or the default one of the bot is used.

    Notes
    -----
    Set these options in the class declaration alongside rcrd's bundle options::

        class Music(PikiBundle, name="Music", localize=True, localization_domain="music"):
            \"\"\"Music commands.\"\"\"

    Bundle constructors do not need to call ``super().__init__``. Translations are cached
    on the bundle instance when a help command prepares its output.
    """

    __piki_name__: str = "PikiBundle"
    __piki_description__: str = ""

    def __init_subclass__(
        cls,
        *,
        name: str | None = None,
        description: str | None = None,
        localize: bool | None = None,
        user_locale: Callable[[Context], str] | None = None,
        localization_domain: str | None = None,
        **options: Any,
    ) -> None:
        super().__init_subclass__(**options)
        cls.__piki_name__ = name or cls.__name__
        if description is None:
            description = inspect.cleandoc(cls.__doc__ or "")
        cls.__piki_description__ = description
        if localize is not None:
            cls._localize = localize
        if user_locale is not None:
            cls._user_locale = staticmethod(user_locale)
        if localization_domain is not None:
            cls._localization_domain = localization_domain

    @property
    def qualified_name(self) -> str:
        """The name of the bundle."""
        return self.__piki_name__

    @property
    def name(self) -> str:  # ty: ignore[incompatible-property-override]
        """The name of the bundle."""
        return self.__piki_name__

    @property
    def description(self) -> str:  # ty: ignore[incompatible-property-override]
        """The description of the bundle."""
        return self.__piki_description__
