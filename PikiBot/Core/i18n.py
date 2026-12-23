"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import enum
import gettext
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, overload

import rcrd
from rcrd import commands
from rcrd.commands.options import check_name, shorten

from .command import LocalizableMixin

_log = logging.getLogger(__name__)

__all__ = (
    "CommandTranslator",
    "TranslationContext",
    "TranslationContextLocation",
    "Translator",
)


class Translator:
    """Loads gettext catalogs and translates strings and supported Discord UI objects.

    Parameters
    ----------
    path: :class:`pathlib.Path`
        Root directory of compiled catalogs, arranged as
        ``<path>/<locale>/LC_MESSAGES/<domain>.mo``.
    default_locale: :class:`str`
        Locale used as the fallback for untranslated messages.
    default_domain: :class:`str`
        Domain used when a translation call does not specify one. The ``.mo`` suffix is optional.
    available_locales: :class:`Sequence`[:class:`str`] | :data:`None`
        Locales to load. If omitted, locales are discovered under ``path``.
    auto_load_catalogs: :class:`bool`
        Load discovered locale/domain catalogs during initialization.

    Attributes
    ----------
    available_locales: :class:`tuple`[:class:`str`, ...]
        Locales configured for this translator.
    available_domains: :class:`tuple`[:class:`str`, ...]
        Domains found in the configured compiled catalogs.

    Notes
    -----
    Catalogs are cached by locale and domain. Non-default locales fall back to
    ``default_locale`` when a message is missing.
    """

    def __init__(
        self,
        *,
        path: Path,
        default_locale: str,
        default_domain: str = "messages",
        available_locales: Sequence[str] | None = None,
        auto_load_catalogs: bool = True,
    ) -> None:
        self.path: Path = path
        self.default_locale: str = default_locale
        self.default_domain: str = default_domain.removesuffix(".mo")
        self.available_locales: tuple[str, ...]

        if available_locales is None:
            self.available_locales = tuple(
                directory.name
                for directory in path.iterdir()
                if directory.is_dir() and (directory / "LC_MESSAGES").is_dir()
            )
        else:
            self.available_locales = tuple(available_locales)

        self._locale_catalog: dict[str, tuple[str, ...]] = {
            locale: tuple(
                catalog.stem
                for catalog in (self.path / locale / "LC_MESSAGES").glob("*.mo")
            )
            for locale in self.available_locales
        }

        # unlike _locale_catalog, this registers all catalogs that were at least
        # seen once in any locale.
        self.available_domains: tuple[str, ...] = tuple(
            sorted(
                {
                    domain
                    for domains in self._locale_catalog.values()
                    for domain in domains
                }
            )
        )

        if auto_load_catalogs:
            self.load_catalogs()

    def get_locale_domains(self, locale: str) -> tuple[str, ...]:
        """Return all available domains for the specified locale."""
        return self._locale_catalog.get(locale, ())

    def load_catalogs(self) -> None:
        """Load every available locale/domain."""
        _log.debug("Loading all catalogs")
        for locale in self.available_locales:
            _log.debug("Loading locale %s", locale)
            for domain in self.get_locale_domains(locale):
                _log.debug("Loading locale %s domain %s", locale, domain)
                self.load_catalog(locale, domain)

    @lru_cache(maxsize=None)
    def load_catalog(
        self, locale: str, domain: str
    ) -> gettext.GNUTranslations | gettext.NullTranslations:
        """Load the translation catalog for the specified locale.

        Parameters
        ----------
        locale: :class:`str`
            The locale for which to load the catalog.
        domain: :class:`str`
            The domain (messages file) for which to load the catalog.

        Returns
        -------
        :class:`gettext.GNUTranslations` | :class:`gettext.NullTranslations`
            The loaded translation catalog for the specified locale and domain.
        """
        domain = domain.removesuffix(".mo")
        catalog = gettext.translation(
            domain=domain,
            localedir=str(self.path),
            languages=[locale],
            fallback=True,
        )
        if locale != self.default_locale:
            catalog.add_fallback(self.load_catalog(self.default_locale, domain))
        return catalog

    def default_catalog(
        self, domain: str
    ) -> gettext.GNUTranslations | gettext.NullTranslations:
        """Alias for :meth:`load_catalog` with ``locale`` as :attr:`default_locale`."""
        return self.load_catalog(self.default_locale, domain)

    def translate_sync(
        self, message: str, locale: str, *, domain: str | None = None
    ) -> str:
        """Synchronous version of :meth:`translate`."""
        if not message:
            # gettext returns the metadata of the catalog for an empty string.
            return message
        # we do not need to call default_catalog as it is used as a fallback in load_catalog
        return self.load_catalog(locale, domain or self.default_domain).gettext(message)

    async def translate(
        self, message: str, locale: str, *, domain: str | None = None
    ) -> str:
        """Translate ``message`` into ``locale`` using the specified domain, or the default
        Translator one.

        Parameters
        ----------
        message: :class:`str`
            The message to translate.
        locale: :class:`str`
            The target locale for the translation.
        domain: :class:`str` | :data:`None`
            The domain to use for the translation. If ``None``, the default domain is used.

        Returns
        -------
        :class:`str`
            The translated message, or the original message if no translation is found.
        """
        return self.translate_sync(message, locale, domain=domain)

    async def _translate_keys(
        self, data: dict[str, Any], keys: Sequence[str], target: str, domain: str | None
    ) -> None:
        for key in keys:
            if data.get(key):
                data[key] = await self.translate(data[key], target, domain=domain)

    async def _translate_item(
        self, item: dict[str, Any], target: str, domain: str | None = None
    ) -> None:
        await self._translate_keys(
            item, ("label", "description", "placeholder", "content"), target, domain
        )
        for option in item.get("options", ()):
            await self._translate_keys(option, ("label", "description"), target, domain)
        for child in item.get("components", ()):
            await self._translate_item(child, target, domain)
        for key in ("component", "accessory"):
            if item.get(key):
                await self._translate_item(item[key], target, domain)

    async def _translate_embed(
        self, embed: dict[str, Any], target: str, domain: str | None = None
    ) -> None:
        await self._translate_keys(embed, ("title", "description"), target, domain)
        for field in embed.get("fields", ()):
            await self._translate_keys(field, ("name", "value"), target, domain)
        if embed.get("author"):
            await self._translate_keys(embed["author"], ("name",), target, domain)
        if embed.get("footer"):
            await self._translate_keys(embed["footer"], ("text",), target, domain)

    @overload
    async def translate_object(
        self, object: str, locale: str, *, domain: str | None = None
    ) -> str: ...

    @overload
    async def translate_object(
        self, object: rcrd.Embed, locale: str, *, domain: str | None = None
    ) -> rcrd.Embed: ...

    @overload
    async def translate_object[C: rcrd.Component](
        self, object: C, locale: str, *, domain: str | None = None
    ) -> C: ...

    @overload
    async def translate_object[C: rcrd.Component](
        self, object: Sequence[C], locale: str, *, domain: str | None = None
    ) -> list[C]: ...

    async def translate_object(
        self,
        object: Any,
        locale: str,
        *,
        domain: str | None = None,
    ) -> Any:
        """Translate an object to the specified locale.

        rcrd's embeds and components cannot be modified, so this always returns a new object
        and the original one is preserved.

        .. warning::
            rcrd does not expose the ``cache_data`` of a component, so the translated component
            does not have it. Translate the strings before creating components that use it.

        Parameters
        ----------
        object: Any
            The object to translate: a string, an embed, a component, or a sequence of components.
        locale: :class:`str`
            The target locale for the translation.
        domain: :class:`str` | :data:`None`
            The catalog domain to use for all text in the object.

        Returns
        -------
        Any
            The translated object.
        """
        if isinstance(object, str):
            return await self.translate(object, locale, domain=domain)
        if isinstance(object, (list, tuple)):
            return [
                await self.translate_object(item, locale, domain=domain)
                for item in object
            ]
        if isinstance(object, rcrd.Embed):
            data = object.to_dict()
            await self._translate_embed(data, locale, domain)
            return rcrd.Embed.from_dict(data)
        if isinstance(object, rcrd.Component):
            data = object.to_dict()
            await self._translate_item(data, locale, domain)
            return type(object).from_dict(data)
        raise TypeError(f"Unsupported object type: {type(object).__name__}")

    def reload_automatic_available_locales(self) -> None:
        """Reload the list of automatically available locales."""
        self.available_locales = tuple(
            directory.name
            for directory in self.path.iterdir()
            if directory.is_dir() and (directory / "LC_MESSAGES").is_dir()
        )
        self._reload_locale_catalog()

    def reload_automatic_available_domains(self) -> None:
        """Reload the list of automatically available domains."""
        self.available_domains = tuple(
            sorted(
                {
                    domain
                    for domains in self._locale_catalog.values()
                    for domain in domains
                }
            )
        )

    def _reload_locale_catalog(self) -> None:
        self._locale_catalog = {
            locale: tuple(
                catalog.stem
                for catalog in (self.path / locale / "LC_MESSAGES").glob("*.mo")
            )
            for locale in self.available_locales
        }

    def clear_cache(self) -> None:
        """Clear the catalogs cache.

        This means that whenever a translation is requested after clearing the cache,
        the catalogs will be reloaded from disk.
        """
        self.load_catalog.cache_clear()

    def reload(self) -> None:
        """Reload the whole translator.

        This clears the cache, and reloads all available locales and domains.
        """
        self.clear_cache()
        self.reload_automatic_available_locales()
        self.reload_automatic_available_domains()


class TranslationContextLocation(enum.Enum):
    """Describes which part of a command is being translated."""

    command_name = "command_name"
    command_description = "command_description"
    group_name = "group_name"
    group_description = "group_description"
    parameter_name = "parameter_name"
    parameter_description = "parameter_description"
    choice_name = "choice_name"


@dataclass(frozen=True)
class TranslationContext:
    """The context given to the ``global_domain_getter`` of :class:`~.PikiBot`."""

    location: TranslationContextLocation
    """The part of the command that is being translated."""
    data: commands.CommandNode | commands.CommandParameter | commands.Choice
    """The command, group, parameter or choice the text belongs to."""


class CommandTranslator:
    """Localizes the commands registered on Discord with a :class:`~.Translator`."""

    def __init__(self, translator: Translator) -> None:
        self._underlying: Translator = translator

    def load(self) -> None:
        """Load every catalog."""
        # we can call it here, because if it was already called it'd be cached
        self._underlying.load_catalogs()

    def translate(
        self,
        string: str,
        locale: rcrd.Locale,
        context: TranslationContext,
        *,
        domain: str | None = None,
    ) -> str:
        """Translate a text of a command to a Discord locale."""
        catalog_name = locale.value
        if LocalizableMixin.GLOBAL_CATALOG_VALIDATOR is not None:
            catalog_name = LocalizableMixin.GLOBAL_CATALOG_VALIDATOR(catalog_name)
        if domain is None and LocalizableMixin.GLOBAL_DOMAIN_GETTER is not None:
            domain = LocalizableMixin.GLOBAL_DOMAIN_GETTER(catalog_name, context)
        return self._underlying.translate_sync(string, catalog_name, domain=domain)

    def _translations(
        self,
        string: str,
        location: str,
        data: Any,
        domain: str | None,
        given: Any,
        convert: Callable[[str], str],
    ) -> dict[str, str]:
        context = TranslationContext(TranslationContextLocation[location], data)
        translations: dict[str, str] = {}
        for locale in rcrd.Locale:
            translated = self.translate(string, locale, context, domain=domain)
            if translated == string:
                continue
            try:
                translations[locale.value] = convert(translated)
            except ValueError as error:
                # Discord would reject every command because of a single invalid name.
                _log.warning(
                    "Ignoring the %s translation of %r: %s", locale.value, string, error
                )
        return {**translations, **(given or {})}

    def localize(self, command: commands.CommandNode) -> None:
        """Set the localizations of a command, its parameters and its choices.

        The ones that were given when the command was created are not replaced.
        """
        if (
            not isinstance(command, LocalizableMixin)
            or not isinstance(command, commands.BaseCommand)
            or not command.localize
        ):
            return

        # The original values are kept, so the commands can be localized again.
        given = vars(command).setdefault(
            "_given_localizations",
            (
                command.name_localizations,
                command.description_localizations,
                command.parameters,
            ),
        )
        domain = command.get_localization_domain()
        kind = "group" if isinstance(command, commands.Group) else "command"
        is_menu = isinstance(command, commands.ContextMenu)
        command.name_localizations = self._translations(
            command.name,
            f"{kind}_name",
            command,
            domain,
            given[0],
            _check_menu_name if is_menu else check_name,
        )
        if is_menu:
            return
        command.description_localizations = self._translations(
            command.description,
            f"{kind}_description",
            command,
            domain,
            given[1],
            shorten,
        )
        if isinstance(command, commands.Command):
            command.parameters = {
                name: self._localize_parameter(parameter, domain)
                for name, parameter in given[2].items()
            }

    def _localize_parameter(
        self, parameter: commands.CommandParameter, domain: str | None
    ) -> commands.CommandParameter:
        settings = parameter.settings
        choices = tuple(
            replace(
                choice,
                name_localizations=self._translations(
                    choice.name,
                    "choice_name",
                    choice,
                    domain,
                    choice.name_localizations,
                    shorten,
                ),
            )
            for choice in parameter.resolved.choices
        )
        return replace(
            parameter,
            resolved=replace(parameter.resolved, choices=choices),
            settings=replace(
                settings,
                name_localizations=self._translations(
                    parameter.name,
                    "parameter_name",
                    parameter,
                    domain,
                    settings.name_localizations,
                    check_name,
                ),
                description_localizations=self._translations(
                    parameter.description,
                    "parameter_description",
                    parameter,
                    domain,
                    settings.description_localizations,
                    shorten,
                ),
            ),
        )


def _check_menu_name(name: str) -> str:
    if not 1 <= len(name) <= 32:
        raise ValueError(f"names must have 1 to 32 characters, got {name!r}")
    return name
