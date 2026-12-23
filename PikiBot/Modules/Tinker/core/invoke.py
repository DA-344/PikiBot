"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, override

import rcrd
from rcrd.commands.hooks import run_command
from rcrd.commands.prefixed import _Resolver, split_word

from PikiBot.API import PikiPrefixCommand
from PikiBot.Core.command import lookup_context

if TYPE_CHECKING:
    from PikiBot.API import Bot, Context

__all__ = ("CommandNotFound", "RawCommand", "copy_message", "invoke")


class RawCommand(PikiPrefixCommand):
    """A prefix command whose last parameter receives the text exactly as it was written.

    rcrd removes the quotes of a value that is completely inside them, which changes the meaning
    of code such as ``"hello"``.
    """

    @override
    async def _parse(self, text: str, context: Any, resolver: Any) -> dict[str, Any]:
        values = await super()._parse(text, context, resolver)
        names = [option.parameter for option in self.parameters.values()]
        for _ in names[:-1]:
            _, text = split_word(text)
        if text.strip():
            values[names[-1]] = text.strip()
        return values


class CommandNotFound(rcrd.commands.UsageError):
    """There is no command for a text."""


def copy_message(message: rcrd.Message, bot: Bot, **changes: Any) -> rcrd.Message:
    """Copy a message with other values, which use the format of Discord's API."""
    data = {**message.to_dict(), **changes}
    if data["member"] is not None:
        # The data of a member does not say its server, which is needed to get its permissions.
        data["member"] = {**data["member"], "guild_id": message.guild_id}
    return rcrd.Message.from_dict(data, bot.http)


async def invoke(
    bot: Bot, message: rcrd.Message, text: str, *, raw: bool = False
) -> None:
    """Use the command in ``text``, without a prefix, as if ``message`` had it.

    By default, errors go to the handlers of the command. If ``raw`` is true, checks and hooks
    are skipped and errors are raised.
    """
    with lookup_context(bot.get_context(message)):
        command, rest, _ = bot.commands._search_text(text, message.guild_id)
    if command is None:
        raise CommandNotFound(f"There is no command called `{text.split()[0]}`.")
    if not raw:
        await command.invoke_text(bot, message, rest)
        return
    context = bot.get_context(message, command)
    context.arguments = await command._parse(rest, context, _Resolver(bot, message))
    await command._call(context, context.arguments)


async def invoke_checked(bot: Bot, message: rcrd.Message, text: str) -> Context:
    """Use a command with its checks and hooks, but raise its errors instead of handling them."""
    with lookup_context(bot.get_context(message)):
        command, rest, _ = bot.commands._search_text(text, message.guild_id)
    if command is None:
        raise CommandNotFound(f"There is no command called `{text.split()[0]}`.")
    context = bot.get_context(message, command)
    resolver = _Resolver(bot, message)
    await command._check_settings(context, resolver)
    await run_command(
        context,
        bot.commands,
        lambda: command._parse(rest, context, resolver),
        lambda values: command._call(context, values),
    )
    return context
