"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import copy
import difflib
import itertools
import re
import unicodedata
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from inspect import isawaitable
from typing import TYPE_CHECKING, Any, Self, override
from urllib.parse import urlencode

import rcrd
from rcrd import commands
from rcrd.commands.hooks import passes_checks
from rcrd.commands.options import shorten

from .bundle import PikiBundle
from .command import LocalizableMixin, PikiDuet, PikiPrefixCommand, _GroupCallback
from .context import Context
from .docs import callable_command, docs_path, extension_of, without_summary
from .i18n import N_, Texts

if TYPE_CHECKING:
    from .bot import PikiBot
    from .extension import Extension

__all__ = (
    "Paginator",
    "PikiCollapsibleHelpCommand",
    "PikiDefaultHelpCommand",
    "PikiHelpCommand",
    "PikiMinimalHelpCommand",
)


# The default texts are translated, and so are the ones given to the constructors if the bot has
# translations of them.
tr = Texts(__name__)


def _string_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in text)


def _is_text_command(command: commands.CommandNode) -> bool:
    if isinstance(command, commands.Group):
        return callable_command(command) is not command or any(
            _is_text_command(child) for child in command.commands.values()
        )
    return isinstance(command, (commands.PrefixCommand, commands.Duet))


class Paginator:
    """Splits lines into pages that fit in a Discord message.

    Parameters
    ----------
    prefix: :class:`str` | :data:`None`
        First line of every page.
    suffix: :class:`str` | :data:`None`
        Last line of every page.
    max_size: :class:`int`
        Maximum number of characters of a page.
    """

    def __init__(
        self,
        prefix: str | None = "```",
        suffix: str | None = "```",
        max_size: int = 2000,
    ) -> None:
        self.prefix: str | None = prefix
        self.suffix: str | None = suffix
        self.max_size: int = max_size
        self.clear()

    def clear(self) -> None:
        """Remove every page."""
        self._lines: list[str] = []
        self._pages: list[str] = []

    def copy(self) -> Paginator:
        """Return an empty paginator with the same settings."""
        return Paginator(self.prefix, self.suffix, self.max_size)

    def _render(self, lines: Iterable[str]) -> str:
        parts = (self.prefix, *lines, self.suffix)
        return "\n".join(part for part in parts if part is not None)

    def __len__(self) -> int:
        return sum(len(page) for page in self.pages)

    def add_line(self, line: str = "", *, empty: bool = False) -> None:
        """Add a line to the current page, or to a new one if it does not fit.

        Raises
        ------
        RuntimeError
            The line does not fit in a page.
        """
        if len(self._render([line])) > self.max_size:
            raise RuntimeError("Line exceeds the maximum page size")
        if len(self._render([*self._lines, line])) > self.max_size:
            self.close_page()
        self._lines.append(line)
        if empty and len(self._render([*self._lines, ""])) <= self.max_size:
            self._lines.append("")

    def close_page(self) -> None:
        """Finish the current page."""
        if self._lines:
            self._pages.append(self._render(self._lines))
            self._lines = []

    @property
    def pages(self) -> list[str]:
        """The rendered pages."""
        if self._lines:
            return [*self._pages, self._render(self._lines)]
        return list(self._pages)


class PikiHelpCommand:
    """Base help command that resolves and displays localized command metadata.

    Parameters
    ----------
    show_hidden: :class:`bool`
        Whether to show hidden commands.
    verify_checks: :class:`bool`
        Whether to only show the commands whose checks pass, and the ones that the default
        permissions let the user use.
    command_attrs: :class:`Mapping`[:class:`str`, :data:`Any`] | :data:`None`
        Options of the command itself, such as ``name`` and ``aliases``.

    Attributes
    ----------
    context: :class:`Context`
        Context of the current help invocation.
    prefix: :class:`str`
        Prefix used in the current help invocation.
    text_prefix: :class:`str`
        Prefix of the commands used in messages, even if the help was not used in one.

    Notes
    -----
    Localized names and help text are cached before formatting. Subclasses can
    override the formatting methods to customize the output. Every invocation uses
    its own copy of the help command.
    """

    context: Context
    prefix: str
    text_prefix: str = ""
    command_cls: type[PikiPrefixCommand | PikiDuet] = PikiPrefixCommand
    """Class of the command, which decides if it can be used with a prefix or also as a slash command."""

    def __init__(
        self,
        *,
        show_hidden: bool = False,
        verify_checks: bool = True,
        command_attrs: Mapping[str, Any] | None = None,
    ) -> None:
        self.show_hidden: bool = show_hidden
        self.verify_checks: bool = verify_checks
        self.command_attrs: dict[str, Any] = {
            "name": "help",
            "description": N_("Shows this message"),
            "help": "",
            **(command_attrs or {}),
        }
        self._command: PikiPrefixCommand | PikiDuet | None = None
        self._permissions: int | None = None

    def copy(self) -> Self:
        """Return the copy used by one invocation."""
        return copy.copy(self)

    @property
    def command(self) -> PikiPrefixCommand | PikiDuet | None:
        """The command added to the bot."""
        return self._command

    @property
    def command_name(self) -> str:
        """The name of the help command."""
        return self.command_attrs["name"]

    def add_to_bot(self, bot: PikiBot) -> None:
        """Add the command to a bot. This is called when it is set as its help command."""

        async def help(ctx: Context, command: str | None = None) -> None:
            """Show the help.

            Parameters
            ----------
            command:
                The name of what you want to know more about
            """
            await self.copy().command_callback(ctx, command=command)

        self._command = self.command_cls(help, **self.command_attrs)
        bot.add(self._command)

    def remove_from_bot(self, bot: PikiBot) -> None:
        """Remove the command from a bot."""
        if self._command is not None:
            bot.remove(self._command)
            self._command = None

    async def _find_prefix(self, ctx: Context) -> str:
        if ctx.message is None:
            return "/"
        prefix: Any = ctx.client.prefix
        if callable(prefix):
            prefix = prefix(ctx.message)
            if isawaitable(prefix):
                prefix = await prefix
        prefixes = (prefix,) if isinstance(prefix, str) else tuple(prefix or ())
        content = ctx.message.content
        used = next((item for item in prefixes if content.startswith(item)), "")
        user = ctx.client.user
        if user is not None and used.strip() in (f"<@{user.id}>", f"<@!{user.id}>"):
            return f"@{user.username} "
        return used

    async def command_callback(
        self, ctx: Context, /, *, command: str | None = None
    ) -> None:
        """Find what the user asked for, and call the method that sends its help."""
        self.context = ctx
        # The sentences are in the language of the descriptions, which is the one of the user if
        # only they can see the answer.
        command_ = self._command
        locale = ctx.locale if command_ is None else command_.get_user_locale(ctx)
        with ctx.client.use_locale(locale):
            await self._answer(ctx, command)

    async def _answer(self, ctx: Context, command: str | None) -> None:
        self.prefix = await self._find_prefix(ctx)
        self.text_prefix = (
            self.prefix
            if ctx.message is not None
            else await ctx.client.prefixes.shown(ctx.guild_id)
        )

        for item in ctx.client.commands.walk():
            for node in {item, callable_command(item)}:
                if isinstance(node, LocalizableMixin):
                    await node.cache_localized_help(ctx)
        for bundle in ctx.client.bundles.values():
            if isinstance(bundle, PikiBundle):
                await bundle.cache_localized_help(ctx)

        await self.prepare_help_command(ctx, command)

        # People can write the name as they see it, like "!eco menu" or "/eco menu".
        command = re.sub(r"^</(.+):\d+>$", r"\1", (command or "").strip())
        command = command.removeprefix(self.text_prefix).removeprefix("/").strip()
        if not command:
            return await self.send_bot_help(self.get_bot_mapping())

        if await self.send_category_help(command):
            return None

        keys = command.split()
        cmd = await self.get_localized_command(ctx, keys[0])
        if cmd is None:
            return await self.send_error_message(self.command_not_found(keys[0]))

        for key in keys[1:]:
            found = None
            if isinstance(cmd, commands.Group):
                found = await self.get_localized_command(ctx, key, parent=cmd)
            if found is None:
                return await self.send_error_message(
                    self.subcommand_not_found(cmd, key)
                )
            cmd = found

        if isinstance(cmd, commands.Group):
            return await self.send_group_help(cmd)
        return await self.send_command_help(cmd)

    async def prepare_help_command(self, ctx: Context, command: str | None, /) -> None:
        """Called before the help is sent. It does nothing by default."""

    async def send_category_help(self, name: str, /) -> bool:
        """Send the help of the category with a name, and return whether there is one.

        Categories are searched before commands. They are bundles by default.
        """
        bundle = self.get_bundle(name)
        if bundle is None:
            return False
        await self.send_bundle_help(bundle)
        return True

    async def send_bot_help(
        self, mapping: Mapping[rcrd.Bundle | None, list[commands.CommandNode]], /
    ) -> None:
        """Called when the help command is used without arguments."""

    async def send_bundle_help(self, bundle: rcrd.Bundle, /) -> None:
        """Called when the help of a bundle is requested."""

    async def send_group_help(self, group: commands.Group, /) -> None:
        """Called when the help of a group is requested."""

    async def send_command_help(self, command: commands.CommandNode, /) -> None:
        """Called when the help of a command is requested."""

    async def send_error_message(self, error: str, /) -> None:
        """Called when the requested command does not exist."""
        await self.send(error)

    async def send(self, content: str) -> None:
        """Send a message to where the help command was used, without mentioning anyone."""
        await self.context.respond(content, allowed_mentions={"parse": []})

    def command_not_found(self, string: str, /) -> str:
        """Return the message sent when a command does not exist."""
        return tr('No command called "{name}" found.', name=string)

    def subcommand_not_found(
        self, command: commands.CommandNode, string: str, /
    ) -> str:
        """Return the message sent when a command does not have a subcommand."""
        if isinstance(command, commands.Group) and command.commands:
            return tr(
                'Command "{command}" has no subcommand named {name}',
                command=self._localized_qualified_name(command),
                name=string,
            )
        return tr(
            'Command "{command}" has no subcommands.',
            command=self._localized_qualified_name(command),
        )

    def get_bot_mapping(
        self,
    ) -> dict[rcrd.Bundle | None, list[commands.CommandNode]]:
        """Return the commands of the bot, grouped by bundle."""
        mapping: dict[rcrd.Bundle | None, list[commands.CommandNode]] = {}
        for command in self.get_commands():
            mapping.setdefault(command.bundle, []).append(command)
        return mapping

    def get_extension_mapping(
        self,
    ) -> dict[Extension | None, list[commands.CommandNode]]:
        """Return the commands of the bot, grouped by the module or plugin they come from.

        The ones that do not come from an extension are the last ones, with ``None`` as the key.
        """
        extensions = self.context.client.extensions
        mapping: dict[Extension | None, list[commands.CommandNode]] = {
            extension: [] for extension in (*extensions, None)
        }
        for command in self.get_commands():
            mapping[self.get_extension(command)].append(command)
        return {key: found for key, found in mapping.items() if found}

    def get_extension(self, command: commands.CommandNode, /) -> Extension | None:
        """Return the module or plugin a command comes from."""
        return extension_of(self.context.client.extensions, command)

    def is_listed(self, command: commands.CommandNode, /) -> bool:
        """Whether a type of command is part of the help. Only text commands are by default."""
        return _is_text_command(command)

    def get_commands(
        self,
        *,
        parent: commands.Group | None = None,
        bundle: rcrd.Bundle | None = None,
    ) -> list[commands.CommandNode]:
        """Return the commands that can be used where the help was requested."""
        tree = self.context.client.commands
        found: Iterable[commands.CommandNode] = (
            (*tree, *tree.prefix_commands)
            if parent is None
            else parent.commands.values()
        )
        return [
            command
            for command in found
            if self.is_listed(command)
            and (bundle is None or command.bundle is bundle)
            and (not command.guild_ids or self.context.guild_id in command.guild_ids)
        ]

    def get_bundle(self, name: str, /) -> rcrd.Bundle | None:
        """Find a bundle by its source name, or by its localized one."""
        bundles = self.context.client.bundles
        if name in bundles:
            return bundles[name]
        requested = name.casefold()
        for bundle in bundles.values():
            if not isinstance(bundle, PikiBundle) or not bundle.is_localized(
                self.context.client
            ):
                continue
            translated = self._localized_bundle_name(bundle.name)
            if translated.casefold() == requested:
                return bundle
        return None

    async def _get_permissions(self) -> int:
        """The permissions of the user, which are only fetched once."""
        if self._permissions is None:
            member = self.context.member
            granted = None if member is None else member.permissions
            if member is not None and granted is None:
                granted = await member.fetch_permissions()
            self._permissions = int(granted or 0)
        return self._permissions

    async def _has_permissions(self, command: commands.CommandNode) -> bool:
        """Whether the default permissions of a command, and of its groups, let the user use it."""
        if self.context.guild_id is None:
            return True
        for node in (command, *command.parents):
            if node.default_member_permissions is None:
                continue
            permissions = await self._get_permissions()
            if permissions & int(rcrd.Permissions.ADMINISTRATOR):
                return True
            # No permissions means that only administrators can use the command.
            needed = int(node.default_member_permissions)
            if needed == 0 or permissions & needed != needed:
                return False
        return True

    async def _can_run(self, command: commands.CommandNode) -> bool:
        if not await self._has_permissions(command):
            return False
        node = callable_command(command)
        source = self.context.message or self.context.interaction
        assert source is not None
        ctx = self.context.client.get_context(
            source,
            node,  # ty: ignore[invalid-argument-type]
        )
        return await passes_checks(ctx, self.context.client.commands)

    async def filter_commands(
        self,
        commands: Iterable[commands.CommandNode],
        /,
        *,
        sort: bool = False,
        key: Callable[[commands.CommandNode], Any] | None = None,
    ) -> list[commands.CommandNode]:
        """Return the commands that can be shown to the user."""
        found = [
            command
            for command in commands
            if (self.show_hidden or not getattr(command, "hidden", False))
            and (not self.verify_checks or await self._can_run(command))
        ]
        if sort:
            found.sort(key=key or (lambda command: command.name))
        return found

    def get_max_size(self, commands: Sequence[Any], /) -> int:
        """Return the width of the longest name."""
        return max((_string_width(command.name) for command in commands), default=0)

    def _localized_name(self, command: commands.CommandNode) -> str:
        if not isinstance(command, LocalizableMixin):
            return command.name
        names = command._localized_names(self.context)
        return names[0] if names else command.name

    def _help_name(self) -> str:
        """Return what has to be written to use the help command."""
        command = self._command
        name = self.command_name if command is None else self._localized_name(command)
        return f"{self.prefix}{name}"

    def _localized_options(
        self, command: commands.CommandNode
    ) -> list[tuple[str, str, commands.CommandParameter]]:
        """Return the name, the description and the parameter of every option."""
        command = callable_command(command)
        names: Mapping[str, str] = {}
        descriptions: Mapping[str, str] = {}
        if isinstance(command, LocalizableMixin):
            locale = command.get_user_locale(self.context)
            names = command.translated_parameter_names.get(locale, {})
            descriptions = command.translated_parameter_descriptions.get(locale, {})
        return [
            (
                names.get(key, option.name),
                descriptions.get(key, option.description),
                option,
            )
            for key, option in command.parameters.items()
        ]

    def _signature(self, command: commands.CommandNode) -> str:
        """Return the options of a command as rcrd writes them, with their localized names."""
        return " ".join(
            f"<{name}>"
            if option.required
            else f"[{name}{'...' if option.variadic else ''}]"
            for name, _, option in self._localized_options(command)
        )

    def _localized_description(self, command: commands.CommandNode) -> str:
        if isinstance(command, LocalizableMixin):
            locale = command.get_user_locale(self.context)
            description = command.translated_descriptions.get(
                locale, command.description
            )
        else:
            description = command.description
        # rcrd uses this text when a command does not have a description.
        return "" if description == "..." else description

    def _localized_help(self, command: commands.CommandNode) -> str:
        if not isinstance(command, LocalizableMixin):
            return ""
        locale = command.get_user_locale(self.context)
        text = command.translated_help.get(locale, command.help) or ""
        # The description is the first paragraph of the docstring unless it is given.
        return without_summary(text, command)

    def _localized_bundle_name(self, name: str) -> str:
        """Return a localized category name when it belongs to a PikiBundle."""
        suffix = ":" if name.endswith(":") else ""
        bundle = self.context.client.bundles.get(name.removesuffix(":"))
        if not isinstance(bundle, PikiBundle) or not bundle.is_localized(
            self.context.client
        ):
            return name
        locale = bundle.get_user_locale(self.context)
        return f"{bundle.translated_names.get(locale, bundle.name)}{suffix}"

    def _localized_bundle_description(self, bundle: rcrd.Bundle) -> str:
        """Return the bundle description for this context's locale."""
        if not isinstance(bundle, PikiBundle):
            return ""
        locale = bundle.get_user_locale(self.context)
        return bundle.translated_descriptions.get(locale, bundle.description)

    def _localized_qualified_name(self, command: commands.CommandNode) -> str:
        if isinstance(command, _GroupCallback) and command.parent is not None:
            command = command.parent  # it is used with the name of the group
        nodes = (*reversed(command.parents), command)
        return " ".join(self._localized_name(node) for node in nodes)

    def _format_signature(
        self, command: commands.CommandNode, *, include_parameters: bool = True
    ) -> str:
        nodes = tuple(reversed(command.parents))
        name = self._localized_name(command)
        aliases = getattr(command, "aliases", ())
        path = [
            *(self._localized_name(node) for node in nodes),
            f"[{'|'.join((name, *aliases))}]" if aliases else name,
        ]
        if include_parameters and (signature := self._signature(command)):
            path.append(signature)
        return f"{self.prefix}{' '.join(path)}"

    def get_command_signature(self, command: commands.CommandNode, /) -> str:
        """Return the names and the parameters of a command."""
        return self._format_signature(command)

    async def get_localized_command(
        self,
        ctx: Context,
        command_name: str,
        /,
        *,
        parent: commands.Group | None = None,
    ) -> commands.CommandNode | None:
        """Resolve source names first, then localized names and aliases."""
        candidates = self.get_commands(parent=parent)
        name = command_name.casefold()
        for candidate in candidates:
            if name in (candidate.name, *getattr(candidate, "aliases", ())):
                return candidate

        for candidate in candidates:
            if not isinstance(candidate, LocalizableMixin):
                continue
            names = await candidate.get_localized_names(ctx)
            if any(value.casefold() == name for value in names):
                return candidate
        return None


class _PaginatedHelpCommand(PikiHelpCommand):
    paginator: Paginator

    def __init__(
        self,
        *,
        paginator: Paginator,
        sort_commands: bool,
        commands_heading: str,
        no_category: str,
        dm_help: bool | None,
        dm_help_threshold: int,
        **options: Any,
    ) -> None:
        super().__init__(**options)
        self.paginator = paginator
        self.sort_commands: bool = sort_commands
        self.commands_heading: str = commands_heading
        self.no_category: str = no_category
        self.dm_help: bool | None = dm_help
        self.dm_help_threshold: int = dm_help_threshold

    @override
    def copy(self) -> Self:
        result = super().copy()
        result.paginator = self.paginator.copy()
        return result

    async def send_pages(self) -> None:
        """Send the pages to the channel, or to the user depending on ``dm_help``."""
        send: Callable[[str], Awaitable[Any]] = self.send
        if self.dm_help or (
            self.dm_help is None and len(self.paginator) > self.dm_help_threshold
        ):
            send = self.context.author.send
        for page in self.paginator.pages:
            await send(page)

    def _add_text(self, text: str) -> None:
        try:
            self.paginator.add_line(text, empty=True)
        except RuntimeError:
            for line in text.splitlines():
                self.paginator.add_line(line)
            self.paginator.add_line()

    def _category(self, command: commands.CommandNode) -> str:
        bundle = command.bundle
        if bundle is None:
            return tr(self.no_category)
        return getattr(bundle, "name", type(bundle).__name__)

    async def _by_category(self) -> list[tuple[str, list[commands.CommandNode]]]:
        filtered = await self.filter_commands(
            self.get_commands(), sort=True, key=self._category
        )
        groups = itertools.groupby(filtered, key=self._category)
        return [
            (
                category,
                sorted(items, key=lambda command: command.name)
                if self.sort_commands
                else list(items),
            )
            for category, items in groups
        ]


class PikiDefaultHelpCommand(_PaginatedHelpCommand):
    """Default help output, with localized command and parameter descriptions.

    Parameters
    ----------
    width: :class:`int`
        Maximum number of characters of a line that describes a command.
    indent: :class:`int`
        Number of spaces before every command.
    sort_commands: :class:`bool`
        Whether to sort the commands by name.
    show_parameter_descriptions: :class:`bool`
        Whether to describe the parameters below a command, instead of showing them after its name.
    arguments_heading: :class:`str`
        Text shown before the parameters.
    commands_heading: :class:`str`
        Text shown before the commands of a group or bundle.
    default_argument_description: :class:`str`
        Description of the parameters that do not have one.
    no_category: :class:`str`
        Category of the commands that do not belong to a bundle.
    dm_help: :class:`bool` | :data:`None`
        Whether to send the help in a direct message. If ``None``, this is only done when it is
        longer than ``dm_help_threshold``.
    dm_help_threshold: :class:`int`
        Number of characters used when ``dm_help`` is ``None``.
    paginator: :class:`Paginator` | :data:`None`
        Paginator used to split the output.
    **options: :data:`Any`
        Options forwarded to :class:`PikiHelpCommand`.
    """

    def __init__(
        self,
        *,
        width: int = 80,
        indent: int = 2,
        sort_commands: bool = True,
        show_parameter_descriptions: bool = True,
        arguments_heading: str = N_("Arguments:"),
        commands_heading: str = N_("Commands:"),
        default_argument_description: str = N_("No description given"),
        no_category: str = N_("No Category"),
        dm_help: bool | None = False,
        dm_help_threshold: int = 1000,
        paginator: Paginator | None = None,
        **options: Any,
    ) -> None:
        super().__init__(
            paginator=paginator or Paginator(),
            sort_commands=sort_commands,
            commands_heading=commands_heading,
            no_category=no_category,
            dm_help=dm_help,
            dm_help_threshold=dm_help_threshold,
            **options,
        )
        self.width: int = width
        self.indent: int = indent
        self.show_parameter_descriptions: bool = show_parameter_descriptions
        self.arguments_heading: str = arguments_heading
        self.default_argument_description: str = default_argument_description

    @override
    def get_command_signature(self, command: commands.CommandNode, /) -> str:
        return self._format_signature(
            command, include_parameters=not self.show_parameter_descriptions
        )

    def shorten_text(self, text: str, /) -> str:
        """Shorten a text to the maximum width."""
        if len(text) > self.width:
            return f"{text[: self.width - 3].rstrip()}..."
        return text

    def get_ending_note(self) -> str:
        """Return the text shown at the end."""
        name = self._help_name()
        return tr(
            "Type {help} command for more info on a command.\n"
            "You can also type {help} category for more info on a category.",
            help=name,
        )

    def add_ending_note(self) -> None:
        """Add the ending note after an empty line."""
        if note := self.get_ending_note():
            self.paginator.add_line()
            self.paginator.add_line(note)

    @override
    async def send_bot_help(
        self, mapping: Mapping[rcrd.Bundle | None, list[commands.CommandNode]], /
    ) -> None:
        if description := self.context.client.description:
            self.paginator.add_line(description, empty=True)

        categories = await self._by_category()
        max_size = self.get_max_size(
            [item for _, items in categories for item in items]
        )
        for category, items in categories:
            self.add_indented_commands(items, heading=f"{category}:", max_size=max_size)

        self.add_ending_note()
        await self.send_pages()

    @override
    async def send_bundle_help(self, bundle: rcrd.Bundle, /) -> None:
        description = self._localized_bundle_description(bundle)
        if description:
            self.paginator.add_line(description, empty=True)

        filtered = await self.filter_commands(
            self.get_commands(bundle=bundle), sort=self.sort_commands
        )
        self.add_indented_commands(filtered, heading=self.commands_heading)
        self.add_ending_note()
        await self.send_pages()

    @override
    async def send_group_help(self, group: commands.Group, /) -> None:
        self.add_command_formatting(group)

        filtered = await self.filter_commands(
            self.get_commands(parent=group), sort=self.sort_commands
        )
        self.add_indented_commands(filtered, heading=self.commands_heading)
        if filtered:
            self.add_ending_note()
        await self.send_pages()

    @override
    async def send_command_help(self, command: commands.CommandNode, /) -> None:
        self.add_command_formatting(command)
        await self.send_pages()

    def add_command_formatting(self, command: commands.CommandNode, /) -> None:
        """Add the description, signature, help and parameters of a command."""
        if description := self._localized_description(command):
            self.paginator.add_line(description, empty=True)

        self.paginator.add_line(self.get_command_signature(command), empty=True)

        if help_text := self._localized_help(command):
            self._add_text(help_text)

        if self.show_parameter_descriptions:
            self.add_command_arguments(command)

    def add_indented_commands(
        self,
        commands: Sequence[commands.CommandNode],
        /,
        *,
        heading: str,
        max_size: int | None = None,
    ) -> None:
        """Add a list of commands with their descriptions."""
        if not commands:
            return

        self.paginator.add_line(self._localized_bundle_name(tr(heading)))
        names = [self._localized_name(command) for command in commands]
        max_size = max(max_size or 0, *map(_string_width, names))

        for command, name in zip(commands, names, strict=True):
            width = max_size - (_string_width(name) - len(name))
            description = self._localized_description(command)
            entry = f"{self.indent * ' '}{name:<{width}} {description}"
            self.paginator.add_line(self.shorten_text(entry))

    def add_command_arguments(self, command: commands.CommandNode, /) -> None:
        """Add the parameters of a command with their descriptions."""
        arguments = self._localized_options(command)
        if not arguments:
            return

        self.paginator.add_line(tr(self.arguments_heading))
        max_size = max(_string_width(name) for name, _, _ in arguments)
        for name, description, argument in arguments:
            if not description or description == "...":
                description = tr(self.default_argument_description)
            width = max_size - (_string_width(name) - len(name))
            entry = self.shorten_text(
                f"{self.indent * ' '}{name:<{width}} {description}"
            )
            if not argument.required and argument.default not in (None, "", ()):
                entry += f" {tr('(default: {value})', value=argument.default)}"
            self.paginator.add_line(entry)


class PikiMinimalHelpCommand(_PaginatedHelpCommand):
    """Compact help output with localized command names and short descriptions.

    Parameters
    ----------
    sort_commands: :class:`bool`
        Whether to sort the commands by name.
    commands_heading: :class:`str`
        Text shown before the commands of a group or bundle.
    aliases_heading: :class:`str`
        Text shown before the aliases of a command.
    no_category: :class:`str`
        Category of the commands that do not belong to a bundle.
    dm_help: :class:`bool` | :data:`None`
        Whether to send the help in a direct message. If ``None``, this is only done when it is
        longer than ``dm_help_threshold``.
    dm_help_threshold: :class:`int`
        Number of characters used when ``dm_help`` is ``None``.
    paginator: :class:`Paginator` | :data:`None`
        Paginator used to split the output.
    **options: :data:`Any`
        Options forwarded to :class:`PikiHelpCommand`.

    Notes
    -----
    Use this with ``PikiBot(help_command=PikiMinimalHelpCommand())``. Parameter
    descriptions are not shown.
    """

    def __init__(
        self,
        *,
        sort_commands: bool = True,
        commands_heading: str = N_("Commands"),
        aliases_heading: str = N_("Aliases:"),
        no_category: str = N_("No Category"),
        dm_help: bool | None = False,
        dm_help_threshold: int = 1000,
        paginator: Paginator | None = None,
        **options: Any,
    ) -> None:
        super().__init__(
            paginator=paginator or Paginator(prefix=None, suffix=None),
            sort_commands=sort_commands,
            commands_heading=commands_heading,
            no_category=no_category,
            dm_help=dm_help,
            dm_help_threshold=dm_help_threshold,
            **options,
        )
        self.aliases_heading: str = aliases_heading

    @override
    def get_command_signature(self, command: commands.CommandNode, /) -> str:
        parts = (self._localized_qualified_name(command), self._signature(command))
        return f"{self.prefix}{' '.join(part for part in parts if part)}"

    def get_opening_note(self) -> str:
        """Return the text shown before the commands."""
        name = self._help_name()
        return tr(
            "Use `{help} [command]` for more info on a command.\n"
            "You can also use `{help} [category]` for more info on a category.",
            help=name,
        )

    def get_ending_note(self) -> str | None:
        """Return the text shown at the end. There is none by default."""
        return None

    def _add_opening(self) -> None:
        if description := self.context.client.description:
            self.paginator.add_line(description, empty=True)
        if note := self.get_opening_note():
            self.paginator.add_line(note, empty=True)

    def _add_ending(self) -> None:
        if note := self.get_ending_note():
            self.paginator.add_line()
            self.paginator.add_line(note)

    @override
    async def send_bot_help(
        self, mapping: Mapping[rcrd.Bundle | None, list[commands.CommandNode]], /
    ) -> None:
        self._add_opening()
        for category, items in await self._by_category():
            self.add_bot_commands_formatting(items, category)
        self._add_ending()
        await self.send_pages()

    @override
    async def send_bundle_help(self, bundle: rcrd.Bundle, /) -> None:
        self._add_opening()

        description = self._localized_bundle_description(bundle)
        if description:
            self.paginator.add_line(description, empty=True)

        filtered = await self.filter_commands(
            self.get_commands(bundle=bundle), sort=self.sort_commands
        )
        if filtered:
            name = getattr(bundle, "name", type(bundle).__name__)
            bundle_name = self._localized_bundle_name(name)
            # Translators: the heading is "Commands", such as in "Economy Commands".
            title = tr(
                "{category} {heading}",
                category=bundle_name,
                heading=tr(self.commands_heading),
            )
            self.paginator.add_line(f"**{title}**")
            for command in filtered:
                self.add_subcommand_formatting(command)
            self._add_ending()

        await self.send_pages()

    @override
    async def send_group_help(self, group: commands.Group, /) -> None:
        self.add_command_formatting(group)

        filtered = await self.filter_commands(
            self.get_commands(parent=group), sort=self.sort_commands
        )
        if filtered:
            if note := self.get_opening_note():
                self.paginator.add_line(note, empty=True)
            self.paginator.add_line(f"**{tr(self.commands_heading)}**")
            for command in filtered:
                self.add_subcommand_formatting(command)
            self._add_ending()

        await self.send_pages()

    @override
    async def send_command_help(self, command: commands.CommandNode, /) -> None:
        self.add_command_formatting(command)
        await self.send_pages()

    def add_bot_commands_formatting(
        self, commands: Sequence[commands.CommandNode], heading: str, /
    ) -> None:
        """Add the names of the commands of a category."""
        if not commands:
            return
        self.paginator.add_line(f"__**{self._localized_bundle_name(heading)}**__")
        self.paginator.add_line("\u2002".join(map(self._localized_name, commands)))

    def add_subcommand_formatting(self, command: commands.CommandNode, /) -> None:
        """Add a command and its description."""
        name = self._localized_qualified_name(command)
        description = self._localized_description(command)
        suffix = f" \N{EN DASH} {description}" if description else ""
        self.paginator.add_line(f"{self.prefix}{name}{suffix}")

    def add_aliases_formatting(self, aliases: Sequence[str], /) -> None:
        """Add the aliases of a command."""
        if aliases:
            self.paginator.add_line(
                f"**{tr(self.aliases_heading)}** {', '.join(aliases)}", empty=True
            )

    def add_command_formatting(self, command: commands.CommandNode, /) -> None:
        """Add the description, signature, aliases and help of a command."""
        if description := self._localized_description(command):
            self.paginator.add_line(description, empty=True)

        self.paginator.add_line(self.get_command_signature(command))
        aliases = getattr(command, "aliases", ())
        if aliases:
            self.add_aliases_formatting(aliases)
        else:
            self.paginator.add_line()

        if help_text := self._localized_help(command):
            self._add_text(help_text)


_MESSAGE_SIZE = 3950
"""Characters used in a message. Discord allows 4000 in all of its texts."""
_BLOCK_SIZE = 1800
_ITEMS_PER_COLLAPSIBLE = 10
_BUTTON_ID = "pikihelp:"

type _CommandGroup = tuple[commands.Group | None, list[commands.CommandNode]]


@dataclass
class _Section:
    """An item of a collapsible."""

    label: str
    description: str
    texts: Sequence[str]
    """The content, from the most detailed version to the shortest one."""
    more_id: str | None = None
    """ID of the button that shows everything, which is only added to the shorter versions."""
    level: int = 0

    @property
    def size(self) -> int:
        return sum(map(len, (self.label, self.description, self.texts[self.level])))

    def build(self, *, expanded: bool) -> rcrd.CollapsibleItem:
        parts: list[Any] = [rcrd.TextDisplay(self.texts[self.level])]
        if self.level and self.more_id is not None:
            button = rcrd.Button(
                style=rcrd.ButtonStyle.SECONDARY,
                label=tr("See every command"),
                custom_id=self.more_id,
            )
            parts.append(rcrd.ActionRow([button]))
        return rcrd.CollapsibleItem(
            shorten(self.label),
            parts,
            description=shorten(self.description) if self.description else None,
            expanded=expanded or None,
        )


def _fit(sections: Sequence[_Section], size: int) -> None:
    """Shorten the longest sections until all of them fit in a message, if that is possible."""
    while sum(section.size for section in sections) > size:
        shortable = [s for s in sections if s.level < len(s.texts) - 1]
        if not shortable:
            return
        max(shortable, key=lambda section: section.size).level += 1


def _pack[T](items: Iterable[T], size: Callable[[T], int], limit: int) -> list[list[T]]:
    """Split a list in parts that do not exceed a size."""
    parts: list[list[T]] = []
    used = limit
    for item in items:
        if used + size(item) > limit or not parts:
            parts.append([])
            used = 0
        parts[-1].append(item)
        used += size(item)
    return parts


class PikiCollapsibleHelpCommand(PikiHelpCommand):
    """Help output with a collapsible item for every module and plugin, with its commands inside.

    It includes the commands that can only be used as slash commands, and the ones in the menus of
    messages and users. The ones registered on Discord are shown as links that write the command
    when they are pressed. If there are too many commands for a message, the ones of the biggest
    modules are summarized, with a button to see all of them. If the bot has a dashboard, there are
    also buttons to open it and its documentation.

    The help of a module, group or command can be requested by its name.

    Parameters
    ----------
    slash: :class:`bool`
        Whether the help can be used as a slash command too. Only its user sees the response then.
    color: :class:`int` | :data:`None`
        Color shown next to the help.
    no_category: :class:`str`
        Name of the item with the commands that do not come from a module or a plugin.
    **options: :data:`Any`
        Options forwarded to :class:`PikiHelpCommand`.
    """

    def __init__(
        self,
        *,
        slash: bool = True,
        color: int | None = None,
        no_category: str = N_("Other commands"),
        **options: Any,
    ) -> None:
        super().__init__(**options)
        self.command_attrs = {
            **self.command_attrs,
            "description": N_("See everything that the bot can do"),
            **(options.get("command_attrs") or {}),
        }
        self.command_cls = PikiDuet if slash else PikiPrefixCommand
        self.color: int | None = color
        self.no_category: str = no_category
        self._listener: Any = None
        self._ids: Mapping[str, int] = {}
        self._subject: Extension | commands.CommandNode | None = None

    @override
    def add_to_bot(self, bot: PikiBot) -> None:
        super().add_to_bot(bot)
        command = self._command
        assert command is not None

        async def show_extension(interaction: rcrd.Interaction, name: str) -> None:
            context = bot.get_context(interaction, command)
            await self.copy().command_callback(context, command=name)

        self._listener = rcrd.component_listener(f"{_BUTTON_ID}{{name}}")(
            show_extension
        )
        bot.add(self._listener)

        if isinstance(command, PikiDuet):

            @command.autocomplete("command")
            async def suggest(interaction: rcrd.Interaction, current: str) -> list[str]:
                help_command = self.copy()
                help_command.context = bot.get_context(interaction, command)
                # Like the answer, the names are in the language of the user.
                with bot.use_locale(command.get_user_locale(help_command.context)):
                    return await help_command.get_suggestions(current)

    @override
    def remove_from_bot(self, bot: PikiBot) -> None:
        super().remove_from_bot(bot)
        if self._listener is not None:
            bot.remove(self._listener)
            self._listener = None

    @override
    async def prepare_help_command(self, ctx: Context, command: str | None, /) -> None:
        if ctx.interaction is not None:
            await ctx.defer(ephemeral=True)
        try:
            self._ids = await ctx.client.commands.fetch_ids(ctx.guild_id)
        except rcrd.HTTPException:
            self._ids = {}  # the commands are shown without links

    @override
    def is_listed(self, command: commands.CommandNode, /) -> bool:
        return True

    # -- searching

    async def _collect(
        self, nodes: Iterable[commands.CommandNode]
    ) -> list[_CommandGroup]:
        """Return the commands that can be shown, separated by the group they belong to."""
        found = await self.filter_commands(nodes)
        menus: list[commands.CommandNode] = [
            node for node in found if isinstance(node, commands.ContextMenu)
        ]
        loose = [
            node
            for node in found
            if not isinstance(node, (commands.Group, commands.ContextMenu))
        ]
        result: list[_CommandGroup] = [(None, loose)] if loose else []
        pending = [node for node in found if isinstance(node, commands.Group)]
        while pending:
            group = pending.pop(0)
            children = await self.filter_commands(self.get_commands(parent=group))
            own = [node for node in children if not isinstance(node, commands.Group)]
            callback = getattr(group, "callback_command", None)
            # It is only a shortcut if the group is used with slash commands.
            if isinstance(callback, _GroupCallback) and not self._is_slash(group):
                own.insert(0, callback)
            if own:
                result.append((group, own))
            pending[:0] = [n for n in children if isinstance(n, commands.Group)]
        if menus:
            result.append((None, menus))
        return result

    def find_extension(self, name: str, /) -> Extension | None:
        """Find a loaded module or plugin by its name, or by its localized one."""
        words = name.casefold().split()
        for get_name in (lambda extension: extension.info.name, self._extension_name):
            for extension in self.context.client.extensions:
                if get_name(extension).casefold().split() == words:
                    return extension
        return None

    @staticmethod
    def _extension_name(extension: Extension) -> str:
        return Texts(extension.key)(extension.info.name)

    @staticmethod
    def _extension_description(extension: Extension) -> str:
        return Texts(extension.key)(extension.info.description or "")

    async def get_suggestions(self, current: str, /) -> list[str]:
        """Return the modules, groups and commands whose name contains a text."""
        # The localized names, with the ones of the code, which can be searched too.
        names: dict[str, str] = {}
        for extension, nodes in self.get_extension_mapping().items():
            groups = await self._collect(nodes)
            if groups and extension is not None:
                names.setdefault(self._extension_name(extension), extension.info.name)
            for group, found in groups:
                for node in (group, *found):
                    if node is not None and not isinstance(node, commands.ContextMenu):
                        name = self._localized_qualified_name(node)
                        names.setdefault(name, node.qualified_name)
        text = current.strip().lstrip("/").casefold()
        matching = [
            name
            for name, source in names.items()
            if text in name.casefold() or text in source.casefold()
        ]
        # The shorter names are the ones that lead to the others.
        matching.sort(key=lambda name: len(name.split()))
        return [name for name in matching if len(name) <= 100][:25]

    # -- formatting

    @staticmethod
    def _is_slash(command: commands.CommandNode) -> bool:
        if isinstance(command, commands.Group):
            return any(isinstance(node, commands.Command) for node in command.walk())
        return isinstance(command, commands.Command)

    def _get_prefix(self, command: commands.CommandNode) -> str:
        is_text = _is_text_command(command)
        if is_text and (self.context.message or not self._is_slash(command)):
            return self.text_prefix
        return "/"

    def get_command_reference(self, command: commands.CommandNode, /) -> str:
        """Return the name of a command, as a link if it can be used by pressing it."""
        if isinstance(command, commands.ContextMenu):
            return f"**{self._localized_name(command)}**"
        command_id = self._ids.get(command.qualified_name)
        if command_id is not None and isinstance(command, commands.Command):
            return f"</{command.qualified_name}:{command_id}>"
        prefix = self._get_prefix(command)
        return f"`{prefix}{self._localized_qualified_name(command)}`"

    def get_command_line(self, command: commands.CommandNode, /) -> str:
        """Return the text that describes a command in a list."""
        description = self._localized_description(command)
        if isinstance(command, commands.ContextMenu) and not description:
            is_user = command.type == rcrd.ApplicationCommandType.USER
            description = (
                tr("In the Apps menu of a user")
                if is_user
                else tr("In the Apps menu of a message")
            )
        reference = self.get_command_reference(command)
        return f"{reference} \N{MIDDLE DOT} {description}" if description else reference

    def _summarize(self, group: _CommandGroup, *, describe: bool) -> str:
        node, found = group
        if node is None:
            return ", ".join(map(self.get_command_reference, found))
        name = f"**{self.get_command_reference(node)}**"
        description = self._localized_description(node) if describe else ""
        title = f"{name} \N{MIDDLE DOT} {description}" if description else name
        names = (
            # Translators: the name of a group, without the one of any of its commands.
            tr("alone")
            if isinstance(item, _GroupCallback)
            else self._localized_name(item)
            for item in found
        )
        return f"{title}\n-# {', '.join(names)}"

    def _describe(self, group: _CommandGroup) -> str:
        return "\n".join(map(self.get_command_line, group[1]))

    def _extension_section(
        self, extension: Extension | None, groups: Sequence[_CommandGroup]
    ) -> _Section:
        """Return the item of a module, whose text can have different amounts of detail."""
        count = sum(len(found) for _, found in groups)
        texts = (
            "\n".join(map(self._describe, groups)),
            "\n".join(
                self._summarize(group, describe=True)
                if group[0] is not None and group[0].parent is not None
                else self._describe(group)
                for group in groups
            ),
            "\n".join(self._summarize(group, describe=False) for group in groups),
            tr("{count} commands", count=count),
        )
        section = _Section(
            tr(self.no_category)
            if extension is None
            else self._extension_name(extension),
            "" if extension is None else self._extension_description(extension),
            tuple(dict.fromkeys(texts)),
        )
        if extension is not None and ":" not in extension.info.name:
            more_id = f"{_BUTTON_ID}{extension.info.name}"
            section.more_id = more_id if len(more_id) <= 100 else None
        return section

    def _group_sections(self, groups: Iterable[_CommandGroup]) -> list[_Section]:
        """Return an item for every group, with all of its commands."""
        sections: list[_Section] = []
        for group, found in groups:
            label, description = tr(self.no_category), ""
            if isinstance(found[0], commands.ContextMenu):
                label = tr("Apps menu")
            elif group is not None:
                name = self._localized_qualified_name(group)
                label = f"{self._get_prefix(group)}{name}"
                description = self._localized_description(group)
            lines = map(self.get_command_line, found)
            for part in _pack(lines, lambda line: len(line) + 1, _BLOCK_SIZE):
                sections.append(_Section(label, description, ["\n".join(part)]))
        return sections

    def get_opening_note(self) -> str:
        """Return the text shown before the modules."""
        return tr("Open a module to see its commands.")

    def get_ending_note(self) -> str:
        """Return the text shown at the end of the lists."""
        if self._command is None:
            return ""
        reference = self.get_command_reference(self._command)
        note = tr(
            "Use {help} with the name of a module or a command to know more about it.",
            help=reference,
        )
        return f"-# {note}"

    # -- sending

    async def get_links(self) -> list[rcrd.Button]:
        """Return the buttons that lead to the dashboard and to its documentation."""
        client, guild_id = self.context.client, self.context.guild_id
        url = client.dashboard_url
        if url is None:
            return []
        home = "/"
        if guild_id is not None:
            managing = rcrd.Permissions.MANAGE_GUILD | rcrd.Permissions.ADMINISTRATOR
            if await self._get_permissions() & int(managing):
                home = f"/servers/{guild_id}"
        path, hash_, anchor = docs_path(client, self._subject).partition("#")
        # The documentation is written with the prefix of the server.
        chosen = await client.prefixes.get(guild_id)
        query = f"?{urlencode({'prefix': chosen})}" if chosen else ""
        link = rcrd.ButtonStyle.LINK
        return [
            rcrd.Button(style=link, label=tr("Dashboard"), url=f"{url}{home}"),
            rcrd.Button(
                style=link,
                label=tr("Documentation"),
                url=f"{url}{path}{query}{hash_}{anchor}",
            ),
        ]

    async def send_parts(self, parts: Sequence[Any], *, links: bool = True) -> None:
        """Send a card, without mentioning anyone. The buttons to the dashboard go below it."""
        components: list[Any] = [rcrd.Container(parts, accent_color=self.color)]
        if links and (buttons := await self.get_links()):
            components.append(rcrd.ActionRow(buttons))
        await self.context.respond(
            components=components,
            flags=rcrd.MessageFlags.IS_COMPONENTS_V2,
            allowed_mentions={"parse": []},
            ephemeral=self.context.interaction is not None,
        )

    @override
    async def send(self, content: str) -> None:
        await self.send_parts([rcrd.TextDisplay(content[:_MESSAGE_SIZE])])

    async def send_sections(
        self, title: str, sections: Sequence[_Section], *, expand_first: bool = False
    ) -> None:
        """Send the items in as few messages as possible."""
        title, note = title[:_BLOCK_SIZE], self.get_ending_note()
        _fit(sections, _MESSAGE_SIZE - len(title) - len(note))
        # The title is in the first message and the note is in the last one.
        size = _MESSAGE_SIZE - max(len(title), len(note))
        # A message can have 40 components. The items with a button have three, and the others one.
        # The buttons to the dashboard are three more, with their row.
        most = 10 if any(section.level for section in sections) else 30
        pages = [
            page[index : index + most]
            for page in _pack(sections, lambda section: section.size, size)
            for index in range(0, len(page), most)
        ]
        used = len(title) + len(note) + sum(section.size for section in sections)
        if len(pages) == 1 and used > _MESSAGE_SIZE:
            note = ""
        for number, page in enumerate(pages):
            items = [
                section.build(expanded=expand_first and number == index == 0)
                for index, section in enumerate(page)
            ]
            parts: list[Any] = [rcrd.TextDisplay(title)] if number == 0 else []
            parts += (
                rcrd.Collapsible(items[index : index + _ITEMS_PER_COLLAPSIBLE])
                for index in range(0, len(items), _ITEMS_PER_COLLAPSIBLE)
            )
            if note and number == len(pages) - 1:
                parts.append(rcrd.TextDisplay(note))
            await self.send_parts(parts, links=number == len(pages) - 1)

    async def _send_groups(self, title: str, groups: Sequence[_CommandGroup]) -> None:
        sections = self._group_sections(groups)
        text = "\n".join((title, "", *map(self._describe, groups)))
        count = sum(len(found) for _, found in groups)
        if len(text) <= _MESSAGE_SIZE and (len(sections) <= 1 or count <= 12):
            # They are so few that they do not have to be opened.
            await self.send(text.strip())
        else:
            await self.send_sections(title, sections, expand_first=True)

    @override
    async def send_bot_help(
        self, mapping: Mapping[rcrd.Bundle | None, list[commands.CommandNode]], /
    ) -> None:
        sections: list[_Section] = []
        for extension, nodes in self.get_extension_mapping().items():
            groups = await self._collect(n for n in nodes if n is not self._command)
            if groups:
                sections.append(self._extension_section(extension, groups))
        client = self.context.client
        lines = [
            f"## {client.user.username if client.user is not None else tr('Help')}"
        ]
        if client.description:
            lines.append(client.description)
        if not sections:
            return await self.send("\n".join([*lines, tr("There are no commands.")]))
        lines.append(self.get_opening_note())
        await self.send_sections(
            "\n".join(line for line in lines if line),
            sections,
            expand_first=len(sections) == 1,
        )

    @override
    async def send_category_help(self, name: str, /) -> bool:
        extension = self.find_extension(name)
        if extension is None:
            return False
        # Hidden commands can be shown to whoever knows about them and can use them.
        self.show_hidden = True
        nodes = self.get_extension_mapping().get(extension, [])
        groups = await self._collect(nodes)
        if not groups:
            return False
        await self.send_extension_help(extension, groups)
        return True

    async def send_extension_help(
        self, extension: Extension, groups: Sequence[_CommandGroup], /
    ) -> None:
        """Called when the help of a module or plugin is requested."""
        self._subject = extension
        name = self._extension_name(extension)
        title = f"## {name}\n{self._extension_description(extension)}"
        await self._send_groups(title.strip(), groups)

    @override
    async def send_group_help(self, group: commands.Group, /) -> None:
        self.show_hidden = True
        if not await self._can_run(group):
            return await self.send_error_message(self.command_not_usable(group))
        self._subject = group
        title = "\n".join(self._get_details(group))
        await self._send_groups(title, await self._collect([group]))

    @override
    async def send_command_help(self, command: commands.CommandNode, /) -> None:
        if not await self._can_run(command):
            return await self.send_error_message(self.command_not_usable(command))
        self._subject = command
        await self.send("\n".join(self._get_details(command)))

    def _get_details(self, command: commands.CommandNode) -> list[str]:
        """Return the lines with everything about a command."""
        lines = [f"## {self.get_command_reference(command)}"]
        if description := self._localized_description(command):
            lines.append(description)
        node = callable_command(command)
        # The callback of a group with a fallback is another command of the list.
        if node is not command and not isinstance(node, _GroupCallback):
            return lines
        if help_text := self._localized_help(command):
            lines += ["", help_text]
        if options := self._get_options(node):
            lines += ["", f"**{tr('Options')}**", *options]
        if _is_text_command(node):
            parts = (self._localized_qualified_name(node), self._signature(node))
            usage = f"{self.text_prefix}{' '.join(parts).strip()}"
            lines += ["", f"-# {tr('In a message: `{usage}`', usage=usage)}"]
        if aliases := getattr(command, "aliases", ()):
            names = ", ".join(f"`{alias}`" for alias in aliases)
            lines.append(f"-# {tr('Other names in messages: {names}', names=names)}")
        return lines

    def _get_options(self, command: commands.CommandNode) -> list[str]:
        lines: list[str] = []
        for name, description, option in self._localized_options(command):
            line = f"`{name}`"
            if description and description != "...":
                line += f" \N{MIDDLE DOT} {description}"
            if not option.required:
                line += f" {tr('(optional)')}"
            lines.append(line)
        return lines

    @override
    def command_not_found(self, string: str, /) -> str:
        nodes = [
            node
            for root in self.get_commands()
            if not getattr(root, "hidden", False)
            for node in (
                root,
                *(root.walk() if isinstance(root, commands.Group) else ()),
            )
            if not isinstance(node, commands.ContextMenu)
        ]
        # The names of the code also work, but the localized ones are the ones that are shown.
        names = {
            name: shown
            for node in nodes
            for shown in (self._localized_qualified_name(node),)
            for name in (shown, node.qualified_name)
        }
        wanted = string.casefold()
        names.pop(wanted, None)
        close = [name for name in names if name.split()[-1] == wanted]
        close = close or difflib.get_close_matches(wanted, names, 3)
        if not close:
            return tr("There is nothing called “{name}”.", name=string)
        options = dict.fromkeys(f"`{names[name]}`" for name in close[:3])
        return tr(
            "There is nothing called “{name}”. Did you mean {options}?",
            name=string,
            options=tr(" or ").join(options),
        )

    def command_not_usable(self, command: commands.CommandNode, /) -> str:
        """Return the message sent when the user cannot use a command that exists."""
        # Hidden commands are not revealed.
        if any(getattr(node, "hidden", False) for node in (command, *command.parents)):
            return self.command_not_found(command.qualified_name)
        name = self._localized_qualified_name(command)
        return tr(
            "You cannot use `{command}` here.",
            command=f"{self._get_prefix(command)}{name}",
        )
