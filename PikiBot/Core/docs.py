"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import rcrd
from rcrd import commands

if TYPE_CHECKING:
    from .bot import PikiBot
    from .extension import Extension

__all__ = ("describe_commands", "docs_path")


def callable_command(command: commands.CommandNode) -> commands.CommandNode:
    """Return the callback of a group if it has one, which holds the parameters."""
    return getattr(command, "callback_command", None) or command


def extension_of(
    extensions: Iterable[Extension], command: commands.CommandNode
) -> Extension | None:
    """Return the module or plugin a command comes from."""
    pending = [command]
    while pending:
        node = pending.pop(0)
        if node.bundle is not None:
            module = type(node.bundle).__module__
        else:
            callback = getattr(callable_command(node), "callback", None)
            module = getattr(callback, "__module__", None)
        if module is not None:
            return next((e for e in extensions if e.contains(module)), None)
        # A group without a callback comes from the same place as its commands.
        if isinstance(node, commands.Group):
            pending += node.commands.values()
    return None


def without_summary(text: str | None, command: Any) -> str:
    """Remove the first paragraph of a help text if it is already the description."""
    text = text or ""
    summary = " ".join((command.help or "").split("\n\n", 1)[0].split())
    if summary.rstrip(".") == command.description.rstrip("."):
        return text.partition("\n\n")[2].strip()
    return text


def _is_public(bot: PikiBot, command: commands.CommandNode) -> bool:
    nodes = (command, *command.parents)
    if any(getattr(node, "hidden", False) or node.guild_ids for node in nodes):
        return False
    # What is added outside of the extensions is usually for whoever hosts the bot.
    helper = bot.help_command
    return extension_of(bot.extensions, command) is not None or (
        helper is not None and command is helper.command
    )


def docs_path(bot: PikiBot, item: Extension | commands.CommandNode | None) -> str:
    """The page of the dashboard that explains a module, a group or a command."""
    if item is None:
        return "/docs"
    if isinstance(item, commands.CommandNode):
        if not _is_public(bot, item):
            return "/docs"
        extension = extension_of(bot.extensions, item)
        anchor = "#" + quote(item.qualified_name.lower().replace(" ", "-"))
    else:
        extension, anchor = item, ""
    if extension is None:
        return f"/docs{anchor}"
    kind, _, folder = extension.key.lower().partition(".")
    slug = folder if kind == "modules" else f"plugin-{folder}"
    return f"/docs/{quote(slug)}{anchor}"


def _text(value: str | None) -> str:
    # rcrd uses this text when there is no description.
    return "" if value is None or value == "..." else value


def _permissions(command: commands.CommandNode) -> list[str]:
    """The names of the permissions needed by default. No permissions means only administrators."""
    needed = {
        node.default_member_permissions
        for node in (command, *command.parents)
        if node.default_member_permissions is not None
    }
    names: set[str] = set()
    for value in needed:
        bits = int(value) or int(rcrd.Permissions.ADMINISTRATOR)
        names |= {
            str(flag.name).lower() for flag in rcrd.Permissions if bits & int(flag)
        }
    return sorted(names)


def _describe(command: Any) -> dict[str, Any]:
    is_group = isinstance(command, commands.Group)
    found: dict[str, Any] = {
        "name": command.qualified_name,
        "description": _text(command.description),
        "aliases": list(getattr(command, "aliases", None) or ()),
        "permissions": _permissions(command),
    }
    if isinstance(command, commands.ContextMenu):
        is_user = command.type == rcrd.ApplicationCommandType.USER
        return found | {"kind": "user_menu" if is_user else "message_menu"}
    callback = callable_command(command)
    if is_group:
        # In messages, the name of the group is enough to use this command.
        found["callback"] = "" if callback is command else callback.qualified_name
        return found | {"kind": "group"}
    return found | {
        "kind": "command",
        "slash": isinstance(command, commands.Command),
        "text": isinstance(command, (commands.PrefixCommand, commands.Duet)),
        "help": without_summary(getattr(command, "help", None), command),
        "options": [
            {
                "name": option.name,
                "description": _text(option.description),
                "type": option.resolved.type.name.lower(),
                "required": option.required,
                "variadic": option.variadic,
                "choices": [str(choice.name) for choice in option.resolved.choices],
            }
            for option in command.parameters.values()
        ],
    }


def describe_commands(bot: PikiBot) -> dict[str, Any]:
    """Return the commands that anyone can know about, for the documentation of the dashboard.

    Hidden commands, the ones of a single server, and the ones that do not come from a module or a
    plugin are not included, except for the help.
    """
    sections: dict[str, dict[str, Any]] = {}
    tree = bot.commands
    for command in dict.fromkeys((*tree.walk(), *tree.prefix_commands)):
        if not _is_public(bot, command):
            continue
        extension = extension_of(bot.extensions, command)
        key = "" if extension is None else extension.key
        section = sections.setdefault(
            key,
            {
                "key": key,
                "name": "" if extension is None else extension.info.name,
                "description": ""
                if extension is None
                else extension.info.description or "",
                "commands": [],
            },
        )
        section["commands"].append(_describe(command))
    return {
        "prefix": bot.prefixes.default_text,
        "languages": list(bot.available_locales),
        "sections": list(sections.values()),
    }
