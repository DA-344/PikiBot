"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import copy
import functools
import inspect
import re
from collections.abc import Callable, Generator, Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any, ClassVar, Self, overload

import rcrd
from async_lru import alru_cache
from rcrd import commands
from rcrd.commands.prefixed import split_word

from .switches import ModuleDisabled, extension_key

if TYPE_CHECKING:
    from .bot import PikiBot
    from .context import Context
    from .i18n import CommandTranslator, TranslationContext, Translator

__all__ = (
    "LocalizableMixin",
    "PikiCommand",
    "PikiCommandTree",
    "PikiContextMenu",
    "PikiDuet",
    "PikiGroup",
    "PikiPrefixCommand",
    "command",
    "context_menu",
    "duet",
    "group",
    "prefix_command",
)

type TextCommand = commands.PrefixCommand | commands.Duet

# The context of the message whose command is being looked up. rcrd only gives the text and the
# guild ID to the tree, but translated names depend on the locale of the context.
_lookup_context: ContextVar[Context | None] = ContextVar("lookup_context", default=None)


@contextmanager
def lookup_context(context: Context) -> Generator[None]:
    """Use ``context`` to resolve translated names while a text command is looked up."""
    token = _lookup_context.set(context)
    try:
        yield
    finally:
        _lookup_context.reset(token)


def _help_text(callback: Callable[..., Any]) -> str | None:
    """Return the docstring of a callback, without the section that describes its parameters."""
    doc = inspect.getdoc(callback)
    if doc is None:
        return None
    return re.split(r"^Parameters\n-{3,}$", doc, maxsplit=1, flags=re.M)[0].strip()


def localized_key(self: LocalizableMixin, context: Context) -> tuple[Any, ...]:
    return (self.qualified_name, type(self), self.get_user_locale(context))


cache = functools.partial(alru_cache, maxsize=512, key=localized_key)


class LocalizableMixin:
    """Mixin class to add localization support to commands, groups and bundles.

    Parameters
    ----------
    localize: :class:`bool` | :data:`None`
        Whether the object should be localized. If omitted, this is what the ``locales`` of its
        ``extension.yml`` say. Without them, everything is localized if the bot uses i18n.
    user_locale: :class:`Callable`[[:class:`~.Context`], :class:`str`] | :data:`None`
        A function called automatically to determine a user's locale based on the context.
        If this function is ``None``, the interaction locale is used, then the locale of the
        parent group, and finally :attr:`~.Context.locale`, which is the one of the server.
    localization_domain: :class:`str` | :data:`None`
        Gettext domain (catalog) for this object. If omitted, the one of the parent group is used,
        and then the ``catalog`` of its ``extension.yml`` or the default one of the bot.
    help: :class:`str` | :data:`None`
        Long help text. Defaults to the docstring of the callback.
    hidden: :class:`bool`
        Whether help commands omit this command.
    **options: :data:`Any`
        Other options forwarded to the rcrd class.
    """

    GLOBAL_LOCALIZE: ClassVar[bool | None] = None
    GLOBAL_CATALOG_VALIDATOR: ClassVar[Callable[[str], str] | None] = None
    GLOBAL_DOMAIN_GETTER: ClassVar[
        Callable[[str, TranslationContext], str | None] | None
    ] = None

    _localize: bool | None = None
    _user_locale: Callable[[Context], str] | None = None
    _localization_domain: str | None = None
    help: str | None = None
    hidden: bool = False

    if TYPE_CHECKING:
        name: str
        description: str
        parent: commands.Group | None
        parameters: Any

        @property
        def qualified_name(self) -> str: ...

    def __init__(
        self,
        *args: Any,
        localize: bool | None = None,
        user_locale: Callable[[Context], str] | None = None,
        localization_domain: str | None = None,
        help: str | None = None,
        hidden: bool = False,
        **options: Any,
    ) -> None:
        super().__init__(*args, **options)
        if localize is not None:
            self._localize = localize
        self._user_locale = user_locale
        self._localization_domain = localization_domain
        self.hidden = hidden
        callback = getattr(self, "callback", None)
        self.help = _help_text(callback) if help is None and callback else help

    @property
    def source_module(self) -> str | None:
        """The import name of the file it comes from."""
        pending: list[Any] = [self]
        while pending:
            node = pending.pop(0)
            bundle = (
                node if isinstance(node, rcrd.Bundle) else getattr(node, "bundle", None)
            )
            if bundle is not None:
                return type(bundle).__module__
            callback = getattr(
                getattr(node, "callback_command", None) or node, "callback", None
            )
            if callback is not None:
                return getattr(callback, "__module__", None)
            # A group without a callback comes from the same place as its commands.
            if isinstance(node, commands.Group):
                pending += node.commands.values()
        return None

    @property
    def extension_key(self) -> str | None:
        """The folder of the extension it comes from, such as ``Modules.Support``."""
        return extension_key(self.source_module)

    def get_translator(self, bot: PikiBot, /) -> Translator | None:
        """Return the translator of the extension it comes from, or the one of the bot."""
        return bot.translator_for(self.source_module)

    def is_localized(self, bot: PikiBot, /) -> bool:
        """Whether the metadata of this object should be localized."""
        if self._localize is not None:
            return self._localize
        extension = bot.find_extension(self.extension_key)
        if extension is not None and extension.info.locales is not None:
            return extension.info.locales.commands
        return bool(LocalizableMixin.GLOBAL_LOCALIZE)

    def get_user_locale(self, context: Context, /) -> str:
        """Get the user locale based on the context.

        Parameters
        ----------
        context: :class:`~.Context`
            The context from which to determine the user's locale.

        Returns
        -------
        :class:`str`
            The normalized catalog locale for the context.
        """
        parent = getattr(self, "parent", None)
        if self._user_locale is not None:
            locale = self._user_locale(context)
        elif context.interaction is not None and context.interaction.locale:
            locale = context.interaction.locale
        elif isinstance(parent, LocalizableMixin):
            locale = parent.get_user_locale(context)
        else:
            locale = context.locale

        validator = LocalizableMixin.GLOBAL_CATALOG_VALIDATOR
        return validator(locale) if validator is not None else locale

    def get_localization_domain(self) -> str | None:
        """Return this object's domain, inheriting it from its parent if needed."""
        if self._localization_domain is not None:
            return self._localization_domain
        parent = getattr(self, "parent", None)
        # A plugin can add commands to the group of a module, which does not have its catalogs.
        if (
            isinstance(parent, LocalizableMixin)
            and parent.extension_key == self.extension_key
        ):
            return parent.get_localization_domain()
        return None

    @property
    def translated_names(self) -> dict[str, str]:
        """Names cached by catalog locale, kept separate from command aliases."""
        return self.__dict__.setdefault("_translated_names", {})

    @property
    def translated_aliases(self) -> dict[str, tuple[str, ...]]:
        """Translated forms of declared aliases, keyed by catalog locale."""
        return self.__dict__.setdefault("_translated_aliases", {})

    @property
    def translated_descriptions(self) -> dict[str, str]:
        """Localized descriptions, keyed by catalog locale."""
        return self.__dict__.setdefault("_translated_descriptions", {})

    @property
    def translated_help(self) -> dict[str, str | None]:
        """Localized long help text, keyed by catalog locale."""
        return self.__dict__.setdefault("_translated_help", {})

    @property
    def translated_parameter_descriptions(self) -> dict[str, dict[str, str]]:
        """Localized parameter descriptions, grouped by catalog and parameter name."""
        return self.__dict__.setdefault("_translated_parameter_descriptions", {})

    @property
    def translated_parameter_names(self) -> dict[str, dict[str, str]]:
        """Localized parameter names, grouped by catalog and parameter name."""
        return self.__dict__.setdefault("_translated_parameter_names", {})

    def clear_localization_cache(self) -> None:
        """Clear the cached translations for every locale."""
        self.translated_names.clear()
        self.translated_aliases.clear()
        self.translated_descriptions.clear()
        self.translated_help.clear()
        self.translated_parameter_descriptions.clear()
        self.translated_parameter_names.clear()

    def _localized_names(self, context: Context, /) -> tuple[str, ...]:
        translator = self.get_translator(context.client)
        if translator is None or not self.is_localized(context.client):
            return ()
        locale = self.get_user_locale(context)
        if locale not in self.translated_names or locale not in self.translated_aliases:
            domain = self.get_localization_domain()
            self.translated_names[locale] = translator.translate_sync(
                self.name, locale, domain=domain
            )
            self.translated_aliases[locale] = tuple(
                translator.translate_sync(alias, locale, domain=domain)
                for alias in getattr(self, "aliases", ())
            )
        return (self.translated_names[locale], *self.translated_aliases[locale])

    async def get_localized_names(self, context: Context, /) -> tuple[str, ...]:
        """Return the localized name and aliases without cloning the command.

        This is empty if the command is not localized.
        """
        return self._localized_names(context)

    async def cache_localized_help(self, context: Context, /) -> None:
        """Cache help text for this command without making a localized command clone."""
        translator = self.get_translator(context.client)
        if translator is None or not self.is_localized(context.client):
            return

        locale = self.get_user_locale(context)
        self._localized_names(context)
        if locale in self.translated_help:
            return

        domain = self.get_localization_domain()

        async def translate(value: str) -> str:
            return await translator.translate(value, locale, domain=domain)

        self.translated_descriptions[locale] = await translate(self.description)
        self.translated_parameter_descriptions[locale] = {
            name: await translate(parameter.description)
            for name, parameter in getattr(self, "parameters", {}).items()
        }
        self.translated_parameter_names[locale] = {
            name: await translate(parameter.name)
            for name, parameter in getattr(self, "parameters", {}).items()
        }
        self.translated_help[locale] = await translate(self.help or "") or None

    @cache()
    async def get_localized(self, context: Context, /) -> Self:
        """Return the localized version of this command.

        :meth:`.get_user_locale` is used to determine the user's locale based on
        the context.

        Parameters
        ----------
        context: :class:`~.Context`
            The context from which to determine the user's locale for localization.

        Returns
        -------
        Self
            A localized copy, or this object if Discord already localized it for the interaction.
        """
        if context.interaction is not None or not self.is_localized(context.client):
            return self
        await self.cache_localized_help(context)
        locale = self.get_user_locale(context)
        this = copy.copy(self)
        this.name = self.translated_names.get(locale, self.name)
        this.description = self.translated_descriptions.get(locale, self.description)
        this.help = self.translated_help.get(locale, self.help)
        if isinstance(self.parent, LocalizableMixin):
            this.parent = await self.parent.get_localized(context)
        return this


class PikiPrefixCommand(LocalizableMixin, commands.PrefixCommand):
    """Prefix command with optional per-catalog names, aliases, and help text.

    See :class:`LocalizableMixin` for the localization options. The others are forwarded to
    :class:`rcrd.commands.PrefixCommand`.
    """


class PikiDuet(LocalizableMixin, commands.Duet):
    """Command available both with a prefix and as a slash command.

    See :class:`LocalizableMixin` for the localization options. The others are forwarded to
    :class:`rcrd.commands.Duet`.
    """


class PikiCommand(LocalizableMixin, commands.Command):
    """Slash command whose name, description and options can be localized.

    See :class:`LocalizableMixin` for the localization options. The others are forwarded to
    :class:`rcrd.commands.Command`.
    """


class PikiContextMenu(LocalizableMixin, commands.ContextMenu):
    """Context menu command whose name can be localized.

    See :class:`LocalizableMixin` for the localization options. The others are forwarded to
    :class:`rcrd.commands.ContextMenu`.
    """


class _GroupCallback(PikiPrefixCommand):
    """The callback of a group without a fallback, which is used with the name of the group."""

    @property
    def parts(self) -> tuple[str, ...]:
        return super().parts if self.parent is None else self.parent.parts

    @property
    def bundle(self) -> rcrd.Bundle | None:
        return None if self.parent is None else self.parent.bundle

    @bundle.setter
    def bundle(self, value: rcrd.Bundle | None) -> None:
        # rcrd sets this on every node. The callback always belongs to the bundle of its group.
        pass


class PikiGroup(LocalizableMixin, commands.Group, description="..."):
    """Command group that can have a callback and localized metadata.

    Its commands decide how they are used: :meth:`command` adds slash commands,
    :meth:`prefix_command` adds prefix commands, and :meth:`duet` adds both.

    A group can decorate the callback that is called when it is used without a subcommand::

        @group("bank", "Cross-server banking", fallback="status")
        async def bank(ctx: Context) -> None: ...

        @bank.duet()
        async def loans(ctx: Context) -> None: ...

    Parameters
    ----------
    name: :class:`str` | :data:`None`
        Group name shown in Discord.
    description: :class:`str` | :data:`None`
        Group description shown in Discord. Defaults to the first paragraph of the callback's docstring.
    aliases: :class:`Iterable`[:class:`str`]
        The other names that can be used with a prefix.
    fallback: :class:`str` | :data:`None`
        Subcommand name used to invoke the callback as a slash command, because Discord does not
        allow using a group by itself. Its description is the docstring of the callback, or the one
        of the group. If omitted, the callback can only be used with a prefix.
    **options: :data:`Any`
        The options of :class:`LocalizableMixin` and :class:`rcrd.commands.Group`.
    """

    command_cls = PikiCommand
    duet_cls = PikiDuet
    prefix_command_cls = PikiPrefixCommand

    def __init__(
        self,
        name: str | None = None,
        description: str | None = None,
        *,
        fallback: str | None = None,
        **options: Any,
    ) -> None:
        super().__init__(name, description, **options)
        self.fallback: str | None = fallback
        self.callback_command: TextCommand | None = None
        """The command that is called when the group is used without a subcommand."""
        self._has_description = description is not None

    def __call__(self, callback: Callable[..., Any], /) -> Self:
        """Set the callback that is called when the group is used without a subcommand."""
        if self.callback_command is not None:
            raise TypeError(f"{self.qualified_name!r} already has a callback")
        options: dict[str, Any] = {
            "description": self.description if self._has_description else None,
            "localize": self._localize,
        }
        if self.fallback is not None:
            if inspect.getdoc(callback):
                options["description"] = None  # the docstring says what it does
            node = self.duet_cls(callback, name=self.fallback, **options)
            self.add(node)
        else:
            node = _GroupCallback(callback, name=self.name, **options)
            node.parent = self
        self.callback_command = node
        if not self._has_description:
            self.description = node.description
        if self.help is None:
            self.help = _help_text(callback)
        return self

    def _bind(self, instance: Any, bound: dict[int, Any]) -> Self:
        result = super()._bind(instance, bound)
        if self.callback_command is not None:
            node = bound.get(id(self.callback_command))
            if node is None:
                node = self.callback_command._bind(instance, bound)
                node.parent = result
            result.callback_command = node
        return result

    def _adding[C: Any](
        self, create: Callable[[Callable[..., Any]], C]
    ) -> Callable[[Callable[..., Any]], C]:
        def decorator(callback: Callable[..., Any]) -> C:
            node = create(callback)
            self.add(node)
            return node

        return decorator

    def autocomplete(self, option: str) -> Callable[[Any], Any]:
        """A decorator that suggests values for an option of the group's callback."""
        if not isinstance(self.callback_command, commands.Command):
            raise TypeError(f"{self.qualified_name!r} does not have a fallback command")
        return self.callback_command.autocomplete(option)

    def command(
        self, name: str | None = None, *, cls: Any = None, **options: Any
    ) -> Callable[[Callable[..., Any]], Any]:
        """A decorator that adds a :class:`PikiCommand` to the group."""
        return self._adding(command(name, cls=cls or self.command_cls, **options))

    def duet(
        self, name: str | None = None, *, cls: Any = None, **options: Any
    ) -> Callable[[Callable[..., Any]], Any]:
        """A decorator that adds a :class:`PikiDuet` to the group."""
        return self._adding(duet(name, cls=cls or self.duet_cls, **options))

    def prefix_command(
        self, name: str | None = None, *, cls: Any = None, **options: Any
    ) -> Callable[[Callable[..., Any]], Any]:
        """A decorator that adds a :class:`PikiPrefixCommand` to the group."""
        return self._adding(
            prefix_command(name, cls=cls or self.prefix_command_cls, **options)
        )

    def group(
        self,
        name: str,
        description: str | None = None,
        *,
        cls: Any = None,
        **options: Any,
    ) -> Any:
        """Create a :class:`PikiGroup` inside this one. It can be used as a decorator."""
        node = (cls or self.group_cls)(name, description, **options)
        self.add(node)
        return node

    def include(self, *bundles: rcrd.Bundle) -> None:
        """Move the commands and groups of other bundles into this group.

        This makes it possible to write a big group in several bundles::

            class Market(PikiBundle):
                @group("market", "Buy and sell in the country", fallback="offers")
                async def market(self, ctx: Context) -> None: ...

            country = Country()  # has the eco group
            market = Market()
            country.eco.include(market)  # /eco market offers
            bot.add(country)
            bot.add(market)

        The commands keep using the checks, hooks and error handler of their own bundle. The bundles
        are still added to the bot because of their listeners and context menus, which are not moved.
        Discord only reads the permissions and contexts of the outermost group.

        Parameters
        ----------
        *bundles: :class:`rcrd.Bundle`
            The bundles, which have not been added to the bot yet.

        Raises
        ------
        ValueError
            A name is already used, the groups are nested too deeply, or there are more than 25
            commands, which is the limit of Discord.
        """
        for bundle in bundles:
            kept: list[Any] = []
            for item in bundle:
                if isinstance(
                    item, (commands.Command, commands.Group, commands.PrefixCommand)
                ):
                    self.add(item)
                else:
                    kept.append(item)
            bundle._bundle_items = kept


PikiGroup.group_cls = PikiGroup


def command(
    name: str | None = None, *, cls: Any = PikiCommand, **options: Any
) -> Callable[[Callable[..., Any]], Any]:
    """A decorator that transforms a function into a :class:`PikiCommand`, which is a slash command.

    This is a shortcut for :func:`rcrd.command` with ``cls`` as :class:`PikiCommand` by default.
    See :class:`LocalizableMixin` for the additional options.
    """
    return rcrd.command(name, cls=cls, **options)


def prefix_command(
    name: str | None = None, *, cls: Any = PikiPrefixCommand, **options: Any
) -> Callable[[Callable[..., Any]], Any]:
    """A decorator that transforms a function into a :class:`PikiPrefixCommand`.

    This is a shortcut for :func:`rcrd.prefix_command` with ``cls`` as
    :class:`PikiPrefixCommand` by default. See :class:`LocalizableMixin` for the additional options.
    """
    return rcrd.prefix_command(name, cls=cls, **options)


def duet(
    name: str | None = None, *, cls: Any = PikiDuet, **options: Any
) -> Callable[[Callable[..., Any]], Any]:
    """A decorator that transforms a function into a :class:`PikiDuet`.

    This is a shortcut for :func:`rcrd.duet` with ``cls`` as :class:`PikiDuet` by default.
    See :class:`LocalizableMixin` for the additional options.
    """
    return rcrd.duet(name, cls=cls, **options)


def context_menu(
    name: str | None = None, *, cls: Any = PikiContextMenu, **options: Any
) -> Callable[[Callable[..., Any]], Any]:
    """A decorator that transforms a function into a :class:`PikiContextMenu`.

    This is a shortcut for :func:`rcrd.context_menu` with ``cls`` as :class:`PikiContextMenu`
    by default. See :class:`LocalizableMixin` for the additional options.
    """
    return rcrd.context_menu(name, cls=cls, **options)


@overload
def group(name: str, description: str | None = None, **options: Any) -> PikiGroup: ...
@overload
def group[G: PikiGroup](
    name: str, description: str | None = None, *, cls: type[G], **options: Any
) -> G: ...
def group(
    name: str, description: str | None = None, *, cls: Any = PikiGroup, **options: Any
) -> Any:
    """Create a :class:`PikiGroup`, which can be used as a decorator to give it a callback."""
    return cls(name, description, **options)


def _registered_paths(
    command: rcrd.ApplicationCommand,
) -> Generator[tuple[str, int]]:
    """Yield the names that can be mentioned, which are the ones of the subcommands if there are any."""
    kinds = rcrd.ApplicationCommandOptionType
    pending = [(command.name, command.options)]
    while pending:
        path, options = pending.pop()
        nested = [
            (f"{path} {option.name}", option.options)
            for option in options
            if option.kind in (kinds.SUB_COMMAND, kinds.SUB_COMMAND_GROUP)
        ]
        pending += nested
        if not nested:
            yield path, command.id


class PikiCommandTree(commands.CommandTree["PikiBot"]):
    """Command tree that creates PikiBot command classes and finds translated text commands."""

    command_cls = PikiCommand
    context_menu_cls = PikiContextMenu
    group_cls = PikiGroup
    duet_cls = PikiDuet
    prefix_command_cls = PikiPrefixCommand

    translator: CommandTranslator | None = None
    """The translator used to localize the commands registered on Discord."""

    def __init__(self, client: PikiBot | None = None) -> None:
        super().__init__(client)
        self._registered: dict[int | None, dict[str, int]] = {}

    async def sync(
        self, http: rcrd.Http, *, guild: rcrd.SnowflakeLike | None = None
    ) -> list[rcrd.ApplicationCommand]:
        """Localize the commands if there is a translator, and register them on Discord."""
        if self.translator is not None:
            for node in self.walk():
                self.translator.localize(node)
        try:
            return await super().sync(http, guild=guild)
        finally:
            self._registered.clear()

    async def on_error(self, target: Any, error: Exception) -> None:
        """Handle the errors of the commands that do not have an error handler."""
        if isinstance(error, ModuleDisabled) and target is not None:
            from .errors import explain_error  # it needs this file

            await target.respond(f"❌ {explain_error(error, target)}", ephemeral=True)
            return
        await super().on_error(target, error)

    async def fetch_ids(self, guild_id: int | None = None) -> dict[str, int]:
        """Return the IDs of the slash commands registered on Discord, mapped by their full name.

        They are used to mention the commands, like ``</eco menu:ID>``. They are only fetched the
        first time after registering the commands.

        Parameters
        ----------
        guild_id: :class:`int` | :data:`None`
            The guild whose own commands are included, if it has any.

        Raises
        ------
        HTTPException
            Fetching the commands failed.
        """
        scopes: list[int | None] = [None]
        if guild_id is not None and self._scope(guild_id):
            scopes.append(guild_id)
        ids: dict[str, int] = {}
        for scope in scopes:
            if scope not in self._registered:
                registered = await self.client.http.fetch_commands(guild_id=scope)
                self._registered[scope] = {
                    path: command_id
                    for command in registered
                    if command.kind == rcrd.ApplicationCommandType.CHAT_INPUT
                    for path, command_id in _registered_paths(command)
                }
            ids |= self._registered[scope]
        return ids

    @staticmethod
    def _matching(candidates: Iterable[Any], name: str) -> list[Any]:
        found = [
            node
            for node in candidates
            if name == node.name or name in getattr(node, "aliases", ())
        ]
        context = _lookup_context.get()
        if found or context is None:
            return found
        # Source names go first, so a translation can never hide another command.
        return [
            node
            for node in candidates
            if isinstance(node, LocalizableMixin)
            and name in (value.casefold() for value in node._localized_names(context))
        ]

    def _search_text(
        self, text: str, guild_id: int | None
    ) -> tuple[TextCommand | None, str, commands.Group | None]:
        # The same search as rcrd's, with translated names and group callbacks.
        candidates: list[Any] = [
            *(
                node
                for node in self.prefix_commands
                if not node.guild_ids or guild_id in node.guild_ids
            ),
            *(self._scope(guild_id) if guild_id is not None else ()),
            *self._scope(None),
        ]
        path: list[str] = []
        current: commands.Group | None = None
        while True:
            word, rest = split_word(text)
            name = word.casefold()
            found = self._matching(candidates, name) if name else []
            for node in found:
                if isinstance(node, (commands.PrefixCommand, commands.Duet)):
                    return node, rest, current
            groups = [node for node in found if isinstance(node, commands.Group)]
            if name:
                path.append(name)
            if not groups:
                callback = getattr(current, "callback_command", None)
                if callback is not None:
                    return callback, text, current
                return None, " ".join(path), current
            current, text = groups[0], rest
            candidates = [node for item in groups for node in item.commands.values()]
