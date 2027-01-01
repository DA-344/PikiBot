"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import copy
import enum
import gettext
import io
import logging
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, overload, override

import rcrd
from rcrd import commands
from rcrd.commands.options import check_name, shorten

from .command import LocalizableMixin

if TYPE_CHECKING:
    from .bot import PikiBot

_log = logging.getLogger(__name__)

__all__ = (
    "N_",
    "CommandTranslator",
    "Texts",
    "TranslationContext",
    "TranslationContextLocation",
    "Translator",
)


def _read_catalog(path: Path) -> gettext.GNUTranslations:
    """Read the catalog at ``path``, which does not have a suffix.

    The ``.po`` file is enough. The compiled one is only used if it is not older.
    """
    source = path.with_name(f"{path.name}.po")
    compiled = path.with_name(f"{path.name}.mo")
    if compiled.is_file() and (
        not source.is_file() or compiled.stat().st_mtime >= source.stat().st_mtime
    ):
        with compiled.open("rb") as file:
            return gettext.GNUTranslations(file)

    from babel.messages.mofile import write_mo
    from babel.messages.pofile import read_po

    buffer = io.BytesIO()
    with source.open("rb") as file:
        write_mo(buffer, read_po(file, abort_invalid=True))
    buffer.seek(0)
    return gettext.GNUTranslations(buffer)


def _tag(locale: str) -> str:
    return locale.replace("_", "-").casefold()


class Translator:
    """Loads gettext catalogs and translates strings and supported Discord UI objects.

    Parameters
    ----------
    path: :class:`pathlib.Path`
        Root directory of the catalogs, arranged as
        ``<path>/<locale>/LC_MESSAGES/<domain>.po``. They do not have to be compiled, but the
        ``.mo`` files are used if they are up to date.
    default_locale: :class:`str`
        Locale used as the fallback for untranslated messages.
    default_domain: :class:`str`
        Domain used when a translation call does not specify one. The suffix is optional.
    available_locales: :class:`Sequence`[:class:`str`] | :data:`None`
        Locales to load. If omitted, locales are discovered under ``path``.
    auto_load_catalogs: :class:`bool`
        Load discovered locale/domain catalogs during initialization.

    Attributes
    ----------
    available_locales: :class:`tuple`[:class:`str`, ...]
        Locales configured for this translator.
    available_domains: :class:`tuple`[:class:`str`, ...]
        Domains found in the configured catalogs.

    Notes
    -----
    Catalogs are cached by locale and domain. Any locale of Discord can be used: ``es-ES`` and
    ``es-419`` use ``es`` if they do not have a folder of their own, or if it does not have a message.
    Then they fall back to ``default_locale``, and finally to the message itself.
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
        self.default_domain: str = _domain(default_domain)
        self.available_locales: tuple[str, ...] = tuple(available_locales or ())
        # Everything that was asked for, and the files themselves.
        self._catalogs: dict[tuple[str, str], gettext.NullTranslations] = {}
        self._files: dict[tuple[str, str], gettext.NullTranslations] = {}

        if available_locales is None:
            self._find_locales()
        self._reload_locale_catalog()
        # unlike _locale_catalog, this registers all catalogs that were at least
        # seen once in any locale.
        self.available_domains: tuple[str, ...] = ()
        self.reload_automatic_available_domains()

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

    def match_locales(self, locale: str) -> tuple[str, ...]:
        """Return the available locales that can be used for another one, the best ones first.

        The default locale is not included unless it matches.
        """
        requested = _tag(locale)
        language = requested.partition("-")[0]
        tags = {_tag(available): available for available in self.available_locales}
        found = [
            tags[tag] for tag in dict.fromkeys((requested, language)) if tag in tags
        ]
        if not found:
            # Portuguese from Portugal is closer to the one from Brazil than to English.
            found = [
                tags[tag] for tag in sorted(tags) if tag.partition("-")[0] == language
            ][:1]
        return tuple(found)

    def load_catalog(self, locale: str, domain: str) -> gettext.NullTranslations:
        """Load the translation catalog for the specified locale.

        Parameters
        ----------
        locale: :class:`str`
            The locale for which to load the catalog.
        domain: :class:`str`
            The domain (messages file) for which to load the catalog.

        Returns
        -------
        :class:`gettext.NullTranslations`
            The loaded translation catalog for the specified locale and domain, with its fallbacks.
        """
        key = (locale, _domain(domain))
        if key not in self._catalogs:
            catalog = gettext.NullTranslations()
            locales = (
                *self.match_locales(locale),
                *self.match_locales(self.default_locale),
            )
            for name in dict.fromkeys(locales):
                catalog.add_fallback(copy.copy(self._load_file(name, key[1])))
            self._catalogs[key] = catalog
        return self._catalogs[key]

    def _load_file(self, locale: str, domain: str) -> gettext.NullTranslations:
        key = (locale, domain)
        if key not in self._files:
            found = gettext.NullTranslations()
            if domain in self.get_locale_domains(locale):
                path = self.path / locale / "LC_MESSAGES" / domain
                try:
                    found = _read_catalog(path)
                except Exception:
                    # A mistake in a translation should not stop the bot.
                    _log.exception("Could not read the translations of %s", path)
            self._files[key] = found
        return self._files[key]

    def default_catalog(self, domain: str) -> gettext.NullTranslations:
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
        self._find_locales()
        self._reload_locale_catalog()

    def _find_locales(self) -> None:
        self.available_locales = tuple(
            sorted(
                directory.name
                for directory in self.path.iterdir()
                if (directory / "LC_MESSAGES").is_dir()
            )
        )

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
        self._locale_catalog: dict[str, tuple[str, ...]] = {
            locale: tuple(
                sorted(
                    {
                        catalog.stem
                        for catalog in (self.path / locale / "LC_MESSAGES").glob(
                            "*.[mp]o"
                        )
                    }
                )
            )
            for locale in self.available_locales
        }

    def clear_cache(self) -> None:
        """Clear the catalogs cache.

        This means that whenever a translation is requested after clearing the cache,
        the catalogs will be reloaded from disk.
        """
        self._catalogs.clear()
        self._files.clear()

    def reload(self) -> None:
        """Reload the whole translator.

        This clears the cache, and reloads all available locales and domains.
        """
        self.clear_cache()
        self.reload_automatic_available_locales()
        self.reload_automatic_available_domains()


class CoreTranslator(Translator):
    """The translations of the bot itself, such as the ones of the help command.

    Parameters
    ----------
    default_locale: :class:`str`
        Locale used as the fallback for untranslated messages.
    custom: :class:`Translator` | :data:`None`
        The translations of whoever hosts the bot, which replace the ones that come with it.
    """

    PATH = Path(__file__).parent / "locales"

    def __init__(
        self, *, default_locale: str, custom: Translator | None = None
    ) -> None:
        super().__init__(path=self.PATH, default_locale=default_locale)
        self.custom: Translator | None = custom

    @override
    def translate_sync(
        self, message: str, locale: str, *, domain: str | None = None
    ) -> str:
        if self.custom is not None and self.custom.match_locales(locale):
            found = self.custom.translate_sync(message, locale, domain=domain)
            if found != message:
                return found
        # The domain can only be one of the custom ones.
        return super().translate_sync(message, locale)


# The bot and the language of what is being answered in the current task.
_answering: ContextVar[tuple[PikiBot, str] | None] = ContextVar(
    "answering", default=None
)


@contextmanager
def answering(bot: PikiBot, locale: str | None) -> Generator[None]:
    """Make :class:`Texts` use a language. See :meth:`PikiBot.use_locale`."""
    token = _answering.set((bot, locale) if locale is not None else None)
    try:
        yield
    finally:
        _answering.reset(token)


def N_(message: str) -> str:
    """Mark a text that is translated later, such as the ones of a constant. It is returned as it is."""
    return message


class Texts:
    """Translates the texts of a module or plugin without waiting, and without a context.

    It uses the language of the command, button or form that is being answered, so it can be used in
    any function that they call, even for the message of an error::

        tr = Texts(__name__)

        raise NotEnoughMoney(tr("You need {amount}.", amount=amount))

    Anywhere else, such as in a loop, the language is set with :meth:`PikiBot.use_locale`. Texts are
    not translated without it.

    Parameters
    ----------
    module: :class:`str`
        The import name of any file of the extension, such as ``__name__``.
    domain: :class:`str` | :data:`None`
        The catalog. If omitted, the one set in ``extension.yml`` is used.
    """

    def __init__(self, module: str, *, domain: str | None = None) -> None:
        self.module = module
        self.domain = domain

    def __call__(self, message: str, /, **values: Any) -> str:
        """Translate a text, and then replace its ``{placeholders}`` if there are values."""
        found = self._translate(message)
        if not values:
            return found
        try:
            return found.format(**values)
        except (LookupError, ValueError, AttributeError):
            if found == message:
                raise
            # A mistake in a translation should not stop the command.
            _log.exception("Ignoring a translation with wrong placeholders: %r", found)
            return message.format(**values)

    def _translate(self, message: str) -> str:
        current = _answering.get()
        if current is None:
            return message
        bot, locale = current
        translator = bot.translator_for(self.module)
        if translator is None:
            return message
        if LocalizableMixin.GLOBAL_CATALOG_VALIDATOR is not None:
            locale = LocalizableMixin.GLOBAL_CATALOG_VALIDATOR(locale)
        return translator.translate_sync(message, locale, domain=self.domain)


def _domain(name: str) -> str:
    return name.removesuffix(".mo").removesuffix(".po")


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
    """Localizes the commands registered on Discord with the :class:`~.Translator` of each one."""

    def __init__(self, bot: PikiBot) -> None:
        self._bot: PikiBot = bot

    def translate(
        self,
        translator: Translator,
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
        if (
            domain is None
            and LocalizableMixin.GLOBAL_DOMAIN_GETTER is not None
            # The extensions with their own translations choose the catalog too.
            and (
                translator is self._bot.translator
                or isinstance(translator, CoreTranslator)
            )
        ):
            domain = LocalizableMixin.GLOBAL_DOMAIN_GETTER(catalog_name, context)
        return translator.translate_sync(string, catalog_name, domain=domain)

    def _translations(
        self,
        translator: Translator,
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
            translated = self.translate(
                translator, string, locale, context, domain=domain
            )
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
            or not command.is_localized(self._bot)
        ):
            return
        translator = command.get_translator(self._bot)
        if translator is None:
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
            translator,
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
            translator,
            command.description,
            f"{kind}_description",
            command,
            domain,
            given[1],
            shorten,
        )
        if isinstance(command, commands.Command):
            command.parameters = {
                name: self._localize_parameter(translator, parameter, domain)
                for name, parameter in given[2].items()
            }

    def _localize_parameter(
        self,
        translator: Translator,
        parameter: commands.CommandParameter,
        domain: str | None,
    ) -> commands.CommandParameter:
        settings = parameter.settings
        choices = tuple(
            replace(
                choice,
                name_localizations=self._translations(
                    translator,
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
                    translator,
                    parameter.name,
                    "parameter_name",
                    parameter,
                    domain,
                    settings.name_localizations,
                    check_name,
                ),
                description_localizations=self._translations(
                    translator,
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
