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
from ..core.errors import SupportError
from ..core.i18n import tr
from ..core.views import COMPONENTS_V2, ERROR_COLOR, NO_PINGS, Parts

__all__ = ("answered", "respond_error", "show", "tell")

_log = logging.getLogger(__name__)


def _is_private(interaction: rcrd.Interaction) -> bool:
    """Whether the button is in a message that only its user can see, which can be replaced."""
    message = interaction.message
    return message is not None and bool(message.flags & rcrd.MessageFlags.EPHEMERAL)


async def tell(interaction: rcrd.Interaction, parts: Parts) -> None:
    """Send a new message that only the user can see, after deferring."""
    await interaction.followup(
        components=parts, flags=COMPONENTS_V2, allowed_mentions=NO_PINGS, ephemeral=True
    )


async def show(interaction: rcrd.Interaction, parts: Parts) -> None:
    """Replace the message of the button, or send a new one if everybody can see it."""
    if _is_private(interaction):
        await interaction.edit_original_response(
            components=parts, flags=COMPONENTS_V2, allowed_mentions=NO_PINGS
        )
    else:
        await tell(interaction, parts)


async def respond_error(
    interaction: rcrd.Interaction, error: Exception, *, deferred: bool
) -> None:
    if isinstance(error, SupportError):
        text = f"❌ {error.translated()}"
    elif isinstance(error, (rcrd.Forbidden, rcrd.NotFound)):
        text = tr(
            "❌ Discord does not let me do it. Tell the team of the server to check my permissions."
        )
    else:
        _log.error("Unexpected support error", exc_info=error)
        text = tr("❌ Something went wrong. The error has been logged.")
    send = interaction.followup if deferred else interaction.respond
    await send(
        components=views.card(text, ERROR_COLOR),
        flags=COMPONENTS_V2,
        allowed_mentions=NO_PINGS,
        ephemeral=True,
    )


type _Listener[**P] = Callable[Concatenate[Any, rcrd.Interaction, P], Awaitable[None]]


def answered[**P](func: _Listener[P]) -> _Listener[P]:
    """Acknowledge a button or a form before running it, and explain its errors."""

    @functools.wraps(func)
    async def wrapper(
        self: Any, interaction: rcrd.Interaction, /, *args: P.args, **kwargs: P.kwargs
    ) -> None:
        new = not _is_private(interaction)
        await interaction.defer(ephemeral=new, thinking=new)
        try:
            await func(self, interaction, *args, **kwargs)
        except Exception as error:
            await respond_error(interaction, error, deferred=True)

    return wrapper
