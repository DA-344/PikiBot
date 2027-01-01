"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import Annotated

import rcrd
from rcrd.commands import Choice, Option

from PikiBot.API import Context, group

from ..core import views
from ..core.i18n import tr
from ..core.views import COMPONENTS_V2, NO_PINGS
from ..wrapper import QueueMode
from .base import MusicBundle

__all__ = ("QueueBundle",)

_LOOPS = (
    Choice("Nothing", QueueMode.NORMAL.value),
    Choice("Queue", QueueMode.LOOP_ALL.value),
    Choice("Song", QueueMode.LOOP.value),
)


class QueueBundle(MusicBundle, name="Queue", contexts=[rcrd.InteractionContextType.GUILD]):
    """See and change the next songs."""

    @group("queue", "The next songs", fallback="list")
    async def queue(self, ctx: Context) -> None:
        """Show the next songs, with buttons to change them."""
        await ctx.respond(
            components=views.queue_page(self.music.get(ctx.guild_id), 0),
            flags=COMPONENTS_V2,
            allowed_mentions=NO_PINGS,
            ephemeral=True,
        )

    @queue.duet(name="jump")
    async def jump(self, ctx: Context, song: int) -> None:
        """Play a song of the queue now. The others stay.

        Parameters
        ----------
        song:
            The song, or its number in the queue
        """
        player = await self.control(ctx)
        index = self.music.find_index(player, song)
        await self.run_or_vote(ctx, player, self.music.jump_action(player, index))

    @queue.duet(name="move")
    async def move(
        self, ctx: Context, song: int, position: Annotated[int, Option(min_value=1)] = 1
    ) -> None:
        """Change the position of a song. By default, it will be the next one.

        Parameters
        ----------
        song:
            The song, or its number in the queue
        position:
            Its new number. By default, it is the first one
        """
        player = await self.start(ctx)
        index = self.music.find_index(player, song)
        new = min(position, len(player.queue)) - 1
        track = player.queue.move(index, new)
        text = tr("↕️ {song} is now number {position}.", song=views.link(track), position=new + 1)
        await self.done(ctx, player, text)

    @queue.duet(name="remove")
    async def remove(self, ctx: Context, song: int) -> None:
        """Remove a song from the queue.

        Parameters
        ----------
        song:
            The song, or its number in the queue
        """
        player = await self.start(ctx)
        track = player.queue.remove_at(self.music.find_index(player, song))
        await self.done(ctx, player, tr("🗑️ Removed {song}.", song=views.link(track)))

    async def _suggest(self, interaction: rcrd.Interaction, current: str) -> list[Choice]:
        player = self.music.client.player_manager.get(interaction.guild_id or 0)
        if player is None:
            return []
        found = []
        for number, track in enumerate(player.queue, 1):
            label = views.cut(f"{number}. {track.title} — {track.author}", 100)
            if current.casefold() in label.casefold():
                found.append(Choice(label, number))
                if len(found) == 25:
                    break
        return found

    jump.autocomplete("song")(_suggest)
    move.autocomplete("song")(_suggest)
    remove.autocomplete("song")(_suggest)

    @queue.duet(name="shuffle")
    async def shuffle(self, ctx: Context, enabled: bool | None = None) -> None:
        """Play the queue in a random order, or in its own.

        Parameters
        ----------
        enabled:
            By default, this changes to the other one
        """
        player = await self.start(ctx)
        value = self.music.toggle_shuffle(player, enabled)
        await self.done(ctx, player, tr("🔀 Random order.") if value else tr("➡️ In order."))

    @queue.duet(name="loop", aliases=("repeat",))
    async def loop(
        self, ctx: Context, mode: Annotated[str | None, Option(choices=_LOOPS)] = None
    ) -> None:
        """Repeat the song or the queue.

        Parameters
        ----------
        mode:
            What to repeat. By default, this changes to the next one
        """
        player = await self.start(ctx)
        chosen = self.music.set_loop(player, QueueMode(mode) if mode else None)
        await self.done(ctx, player, f"{views.loop_text(chosen)}.")

    @queue.duet(name="autoplay")
    async def autoplay(self, ctx: Context, enabled: bool | None = None) -> None:
        """Play related songs when the queue ends.

        Parameters
        ----------
        enabled:
            By default, this changes to the other one
        """
        player = await self.start(ctx)
        value = self.music.toggle_autoplay(player, enabled)
        text = (
            tr("♾️ Related songs will play when the queue ends.")
            if value
            else tr("♾️ Autoplay is off.")
        )
        await self.done(ctx, player, text)

    @queue.duet(name="clear")
    async def clear(self, ctx: Context) -> None:
        """Remove every song from the queue. The current one continues."""
        player = await self.start(ctx)
        player.queue.clear()
        await self.done(ctx, player, tr("🗑️ The queue is empty."))
