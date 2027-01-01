"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# The texts of the module, in the language of the server. Run ``make i18n-extract`` after changing one.
from __future__ import annotations

from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Any

from PikiBot.API import N_, Texts

if TYPE_CHECKING:
    from PikiBot.API import Bot

__all__ = ("N_", "language_of", "tr", "tr_count")

tr = Texts(__name__)


def tr_count(amount: int, one: str, many: str, **values: Any) -> str:
    """Write an amount, which replaces ``{n}`` in one of the two texts."""
    return tr(one if amount == 1 else many, n=amount, **values)


async def language_of(bot: Bot, guild_id: int) -> AbstractContextManager[None]:
    """Use the language of a server, for what is not the answer to a command or a button.

    Tasks start with the language of whatever created them, so they also need this::

        with await language_of(bot, guild_id):
            ...
    """
    return bot.use_locale(await bot.languages.resolve(guild_id))
