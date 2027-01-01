"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import functools
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Concatenate

import rcrd

from ..core import views
from ..core.errors import GiveawayError
from ..core.i18n import tr
from ..core.views import COMPONENTS_V2, ERROR_COLOR, NO_PINGS, Parts

__all__ = ("answered", "in_panel", "respond_error", "show", "tell")

_log = logging.getLogger(__name__)


def in_panel(interaction: rcrd.Interaction) -> bool:
    """Whether the button is in a message that only its user can see, which can be replaced."""
    message = interaction.message
    return message is not None and bool(message.flags & rcrd.MessageFlags.EPHEMERAL)


async def show(interaction: rcrd.Interaction, parts: Parts) -> None:
    """Show a panel in the message of the button, or in a new one if everybody can see it."""
    if in_panel(interaction):
        await interaction.edit_original_response(
            components=parts, flags=COMPONENTS_V2, allowed_mentions=NO_PINGS
        )
    else:
        await tell(interaction, parts)


async def tell(interaction: rcrd.Interaction, parts: Parts) -> None:
    """Send a new message that only the user can see, after deferring."""
    await interaction.followup(
        components=parts, flags=COMPONENTS_V2, allowed_mentions=NO_PINGS, ephemeral=True
    )


async def respond_error(
    interaction: rcrd.Interaction, error: Exception, *, deferred: bool
) -> None:
    if isinstance(error, GiveawayError):
        text = f"❌ {error}"
    else:
        _log.error("Unexpected giveaway error", exc_info=error)
        text = tr("❌ Something went wrong. The error has been logged.")
    send = interaction.followup if deferred else interaction.respond
    await send(
        components=views.card(text, ERROR_COLOR),
        flags=COMPONENTS_V2,
        allowed_mentions=NO_PINGS,
        ephemeral=True,
    )


type _Listener[**P] = Callable[Concatenate[Any, rcrd.Interaction, P], Awaitable[None]]


def answered[**P](*, new: bool = False) -> Callable[[_Listener[P]], _Listener[P]]:
    """Acknowledge a button or a form before running it, and explain its errors.

    ``new`` is for the ones that always answer with a new message.
    """

    def decorator(func: _Listener[P]) -> _Listener[P]:
        @functools.wraps(func)
        async def wrapper(
            self: Any,
            interaction: rcrd.Interaction,
            /,
            *args: P.args,
            **kwargs: P.kwargs,
        ) -> None:
            fresh = new or not in_panel(interaction)
            await interaction.defer(ephemeral=fresh, thinking=fresh)
            try:
                await func(self, interaction, *args, **kwargs)
            except Exception as error:
                await respond_error(interaction, error, deferred=True)

        return wrapper

    return decorator
