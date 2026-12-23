"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import copy
import itertools
import unicodedata
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from inspect import isawaitable
from typing import TYPE_CHECKING, Any, Self, override

import rcrd
from rcrd import commands

from .bundle import PikiBundle
from .command import LocalizableMixin, PikiPrefixCommand
from .context import Context

if TYPE_CHECKING:
    from .bot import PikiBot

__all__ = (
    "Paginator",
    "PikiDefaultHelpCommand",
    "PikiHelpCommand",
    "PikiMinimalHelpCommand",
)


def _string_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in text)


def _callable_command(command: commands.CommandNode) -> commands.CommandNode:
    """Return the callback of a group if it has one, which holds the parameters."""
    return getattr(command, "callback_command", None) or command


def _signature(command: commands.CommandNode) -> str:
    command = _callable_command(command)
    return command.usage[len(command.qualified_name) :].strip()


def _is_text_command(command: commands.CommandNode) -> bool:
    if isinstance(command, commands.Group):
        return _callable_command(command) is not command or any(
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
        Whether to only show the commands whose checks pass.
    command_attrs: :class:`Mapping`[:class:`str`, :data:`Any`] | :data:`None`
        Options of the help :class:`PikiPrefixCommand`, such as ``name`` and ``aliases``.

    Attributes
    ----------
    context: :class:`Context`
        Context of the current help invocation.
    prefix: :class:`str`
        Prefix used in the current help invocation.

    Notes
    -----
    Localized names and help text are cached before formatting. Subclasses can
    override the formatting methods to customize the output. Every invocation uses
    its own copy of the help command.
    """

    context: Context
    prefix: str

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
            "description": "Shows this message",
            **(command_attrs or {}),
        }
        self._command: PikiPrefixCommand | None = None

    def copy(self) -> Self:
        """Return the copy used by one invocation."""
        return copy.copy(self)

    @property
    def command_name(self) -> str:
        """The name of the help command."""
        return self.command_attrs["name"]

    def add_to_bot(self, bot: PikiBot) -> None:
        """Add the command to a bot. This is called when it is set as its help command."""

        async def help(ctx: Context, command: str | None = None) -> None:
            await self.copy().command_callback(ctx, command=command)

        self._command = PikiPrefixCommand(help, **self.command_attrs)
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
        self.prefix = await self._find_prefix(ctx)

        for item in ctx.client.commands.walk():
            for node in {item, _callable_command(item)}:
                if isinstance(node, LocalizableMixin):
                    await node.cache_localized_help(ctx)
        for bundle in ctx.client.bundles.values():
            if isinstance(bundle, PikiBundle):
                await bundle.cache_localized_help(ctx)

        await self.prepare_help_command(ctx, command)

        if command is None or not command.strip():
            return await self.send_bot_help(self.get_bot_mapping())

        bundle = self.get_bundle(command)
        if bundle is not None:
            return await self.send_bundle_help(bundle)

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
        return f'No command called "{string}" found.'

    def subcommand_not_found(
        self, command: commands.CommandNode, string: str, /
    ) -> str:
        """Return the message sent when a command does not have a subcommand."""
        if isinstance(command, commands.Group) and command.commands:
            return (
                f'Command "{command.qualified_name}" has no subcommand named {string}'
            )
        return f'Command "{command.qualified_name}" has no subcommands.'

    def get_bot_mapping(
        self,
    ) -> dict[rcrd.Bundle | None, list[commands.CommandNode]]:
        """Return the text commands of the bot, grouped by bundle."""
        mapping: dict[rcrd.Bundle | None, list[commands.CommandNode]] = {}
        for command in self.get_commands():
            mapping.setdefault(command.bundle, []).append(command)
        return mapping

    def get_commands(
        self,
        *,
        parent: commands.Group | None = None,
        bundle: rcrd.Bundle | None = None,
    ) -> list[commands.CommandNode]:
        """Return the commands that can be used with a prefix where the help was requested."""
        tree = self.context.client.commands
        found: Iterable[commands.CommandNode] = (
            (*tree, *tree.prefix_commands)
            if parent is None
            else parent.commands.values()
        )
        return [
            command
            for command in found
            if _is_text_command(command)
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
            if not isinstance(bundle, PikiBundle) or not bundle.localize:
                continue
            translated = self._localized_bundle_name(bundle.name)
            if translated.casefold() == requested:
                return bundle
        return None

    async def _can_run(self, command: commands.CommandNode) -> bool:
        node = _callable_command(command)
        source = self.context.message or self.context.interaction
        assert source is not None
        ctx = self.context.client.get_context(
            source,
            node,  # ty: ignore[invalid-argument-type]
        )
        holders = (
            self.context.client.commands,
            command.bundle,
            *command.parents,
            command,
        )
        try:
            for holder in holders:
                for hook in getattr(holder, "_hooks", ()):
                    if hook.kind != "check":
                        continue
                    result = hook.callback(ctx)
                    if isawaitable(result):
                        result = await result
                    if not result:
                        return False
        except commands.CommandError:
            return False
        return True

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
        locale = command.get_user_locale(self.context)
        return command.translated_names.get(locale, command.name)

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
        summary = " ".join((command.help or "").split("\n\n", 1)[0].split())
        if summary == command.description:
            return text.partition("\n\n")[2].strip()
        return text

    def _localized_bundle_name(self, name: str) -> str:
        """Return a localized category name when it belongs to a PikiBundle."""
        suffix = ":" if name.endswith(":") else ""
        bundle = self.context.client.bundles.get(name.removesuffix(":"))
        if not isinstance(bundle, PikiBundle) or not bundle.localize:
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
        if include_parameters and (signature := _signature(command)):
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
            return self.no_category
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
        arguments_heading: str = "Arguments:",
        commands_heading: str = "Commands:",
        default_argument_description: str = "No description given",
        no_category: str = "No Category",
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
        name = f"{self.prefix}{self.command_name}"
        return (
            f"Type {name} command for more info on a command.\n"
            f"You can also type {name} category for more info on a category."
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

        self.paginator.add_line(self._localized_bundle_name(heading))
        names = [self._localized_name(command) for command in commands]
        max_size = max(max_size or 0, *map(_string_width, names))

        for command, name in zip(commands, names, strict=True):
            width = max_size - (_string_width(name) - len(name))
            description = self._localized_description(command)
            entry = f"{self.indent * ' '}{name:<{width}} {description}"
            self.paginator.add_line(self.shorten_text(entry))

    def add_command_arguments(self, command: commands.CommandNode, /) -> None:
        """Add the parameters of a command with their descriptions."""
        command = _callable_command(command)
        arguments = command.parameters
        if not arguments:
            return

        descriptions: Mapping[str, str] = {}
        if isinstance(command, LocalizableMixin):
            descriptions = command.translated_parameter_descriptions.get(
                command.get_user_locale(self.context), {}
            )

        self.paginator.add_line(self.arguments_heading)
        max_size = self.get_max_size(list(arguments.values()))
        for key, argument in arguments.items():
            description = descriptions.get(key, argument.description)
            if not description or description == "...":
                description = self.default_argument_description
            width = max_size - (_string_width(argument.name) - len(argument.name))
            entry = self.shorten_text(
                f"{self.indent * ' '}{argument.name:<{width}} {description}"
            )
            if not argument.required and argument.default not in (None, "", ()):
                entry += f" (default: {argument.default})"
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
        commands_heading: str = "Commands",
        aliases_heading: str = "Aliases:",
        no_category: str = "No Category",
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
        parts = (self._localized_qualified_name(command), _signature(command))
        return f"{self.prefix}{' '.join(part for part in parts if part)}"

    def get_opening_note(self) -> str:
        """Return the text shown before the commands."""
        name = f"{self.prefix}{self.command_name}"
        return (
            f"Use `{name} [command]` for more info on a command.\n"
            f"You can also use `{name} [category]` for more info on a category."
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
            self.paginator.add_line(f"**{bundle_name} {self.commands_heading}**")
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
            self.paginator.add_line(f"**{self.commands_heading}**")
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
                f"**{self.aliases_heading}** {', '.join(aliases)}", empty=True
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
