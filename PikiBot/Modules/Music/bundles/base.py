"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import functools
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, Concatenate

import rcrd
from rcrd.commands import UsageError

from PikiBot.API import Context, PikiBundle, explain_error

from ..core import views
from ..core.errors import explain
from ..core.i18n import tr
from ..core.panels import Panels
from ..core.polls import Action, Polls
from ..core.service import Music
from ..core.views import COMPONENTS_V2, ERROR_COLOR, NO_PINGS, Parts

if TYPE_CHECKING:
    from ..wrapper import Player

_log = logging.getLogger(__name__)


def error_text(error: Exception, ctx: Any = None) -> str:
    """What to answer when something fails."""
    text = (
        explain_error(error, ctx) if isinstance(error, UsageError) else explain(error)
    )
    if text is None:
        _log.error("Unexpected music error", exc_info=error)
        text = tr("Something went wrong. The error has been logged.")
    return f"❌ {text}"


async def tell(interaction: rcrd.Interaction, parts: Parts) -> None:
    """Send a new message that only the user can see, after deferring."""
    await interaction.followup(
        components=parts, flags=COMPONENTS_V2, allowed_mentions=NO_PINGS, ephemeral=True
    )


type _Listener[**P] = Callable[Concatenate[Any, rcrd.Interaction, P], Awaitable[None]]


def answered[**P](func: _Listener[P]) -> _Listener[P]:
    """Acknowledge a button or a form before running it, and explain its errors in private."""

    @functools.wraps(func)
    async def wrapper(
        self: Any, interaction: rcrd.Interaction, /, *args: P.args, **kwargs: P.kwargs
    ) -> None:
        await interaction.defer()
        try:
            await func(self, interaction, *args, **kwargs)
        except Exception as error:
            await tell(interaction, views.card(error_text(error), ERROR_COLOR))

    return wrapper


class MusicBundle(PikiBundle, name="Music", contexts=[rcrd.InteractionContextType.GUILD]):
    """What the bundles of the module share."""

    def __init__(self, music: Music, panels: Panels, polls: Polls) -> None:
        self.music = music
        self.panels = panels
        self.polls = polls

    @rcrd.error_handler
    async def on_command_error(self, ctx: Any, error: Exception) -> None:
        await self.reply(ctx, error_text(error, ctx), color=ERROR_COLOR)

    async def control(self, source: Context | rcrd.Interaction) -> Player:
        """Get the player, if whoever used the command or the button is listening to it."""
        author = source.author
        assert author is not None
        return await self.music.control(source.guild_id, author.id)

    async def start(self, ctx: Context) -> Player:
        """The same as :meth:`control`, for the commands that answer in private."""
        # Changing to another node can take longer than what Discord waits for an answer.
        await ctx.defer(ephemeral=True)
        return await self.control(ctx)

    async def reply(
        self, ctx: Context, text: str, *, color: int | None = views.COLOR
    ) -> None:
        """Answer a command. Only its user sees it, because the panel already shows the changes."""
        await ctx.respond(
            components=views.card(text, color),
            flags=COMPONENTS_V2,
            allowed_mentions=NO_PINGS,
            ephemeral=True,
        )

    async def done(self, ctx: Context, player: Player, text: str) -> None:
        """Answer a command that changed something, and update the panel."""
        self.panels.refresh(player)
        await self.reply(ctx, text)

    async def run_or_vote(self, ctx: Context, player: Player, action: Action) -> None:
        """Do what a command says, or ask the others if they have to agree."""
        member = ctx.member
        assert member is not None
        if not await self.polls.needs_vote(player, member, action):
            await ctx.defer(ephemeral=True)
            await self.done(ctx, player, await action.run())
            return

        async def send(parts: Parts) -> Any:
            return await ctx.respond(
                components=parts, flags=COMPONENTS_V2, allowed_mentions=NO_PINGS
            )

        if not await self.polls.ask(player, member, action, send):
            await self.reply(ctx, tr("🗳️ You voted yes."))
