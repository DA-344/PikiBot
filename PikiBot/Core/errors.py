"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import re
from typing import Any

from rcrd import commands

from .command import LocalizableMixin, _GroupCallback
from .i18n import N_, Texts
from .switches import ModuleDisabled

__all__ = ("explain_error",)

tr = Texts(__name__)

# What rcrd and the bot write in their errors, which are always in English.
_MESSAGES: dict[type[commands.UsageError], tuple[str, ...]] = {
    commands.CheckFailed: (N_("You cannot use this command."),),
    commands.MissingPermissions: (
        N_("You do not have permission to use this command."),
    ),
    commands.WrongContext: (
        N_("This command cannot be used here."),
        N_("This command can only be used in age-restricted channels."),
    ),
    commands.MissingValue: (N_("`{option}` is missing. Usage: `{usage}`"),),
    commands.InvalidValue: (
        N_("`{option}` is not valid."),
        N_("`{option}` is not the right type of channel."),
        N_("`{option}` was not found. Use a mention or an ID."),
        N_("`{option}` must be a member of this server."),
        N_("`{option}` must be one of {names}."),
        # Translators: only the words "yes" and "no" are accepted, so they have to stay in English.
        N_("`{option}` must be `yes` or `no`."),
        N_("`{option}` must have at least {count} characters."),
        N_("`{option}` must have at most {count} characters."),
        N_("`{option}` must be a whole number."),
        N_("`{option}` must be a number."),
        N_("`{option}` must be at least {value}."),
        N_("`{option}` must be at most {value}."),
    ),
    ModuleDisabled: (
        N_(
            "{name} is turned off in this server. Whoever manages the server can turn it on in "
            "the dashboard."
        ),
    ),
}


def _pattern(message: str) -> re.Pattern[str]:
    return re.compile(
        re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>.+?)", re.escape(message)), re.DOTALL
    )


_PATTERNS = {
    kind: [(_pattern(message), message) for message in messages]
    for kind, messages in _MESSAGES.items()
}


def explain_error(error: Exception, context: Any = None) -> str:
    """Return what to tell the user about an error, in the language that is being answered.

    The errors of rcrd, such as a missing option, and :exc:`ModuleDisabled` are always in English,
    so logs are too. This translates them when they are shown. The message of any other error is
    returned as it is::

        @rcrd.error_handler
        async def on_command_error(self, ctx: Context, error: Exception) -> None:
            if isinstance(error, UsageError):
                await ctx.respond(explain_error(error, ctx), ephemeral=True)

    Parameters
    ----------
    error: :class:`Exception`
        The error. It is not modified.
    context: :class:`Context` | :data:`None`
        The context of the command, to translate its name and the ones of its options too.
    """
    text = str(error)
    for pattern, message in _PATTERNS.get(type(error), ()):  # ty: ignore[no-matching-overload]
        if found := pattern.fullmatch(text):
            values = found.groupdict()
            if isinstance(error, ModuleDisabled) and error.module is not None:
                values["name"] = Texts(error.module)(error.name)
            command = getattr(context, "command", None)
            if isinstance(command, LocalizableMixin):
                option = getattr(error, "option", None)
                if option is not None:
                    values["option"] = _translate(command, option.name, context)
                if "usage" in values:
                    values["usage"] = _usage(command, context)
            return tr(message, **values)
    return text


def _translate(command: LocalizableMixin, text: str, context: Any) -> str:
    translator = command.get_translator(context.client)
    if translator is None or not command.is_localized(context.client):
        return text
    return translator.translate_sync(
        text,
        command.get_user_locale(context),
        domain=command.get_localization_domain(),
    )


def _usage(command: Any, context: Any) -> str:
    """The same as the ``usage`` of a command, with translated names."""
    if isinstance(command, _GroupCallback) and command.parent is not None:
        path = (*reversed(command.parent.parents), command.parent)
    else:
        path = (*reversed(command.parents), command)
    names = [
        _translate(node, node.name, context)
        if isinstance(node, LocalizableMixin)
        else node.name
        for node in path
    ]
    for option in command.parameters.values():
        name = _translate(command, option.name, context)
        dots = "..." if option.variadic else ""
        names.append(f"<{name}>" if option.required else f"[{name}{dots}]")
    return " ".join(names)
