"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
from typing import Annotated

import rcrd
from rcrd.commands import Choice, Option

from PikiBot.API import Context, group

from ..core import views
from ..core.i18n import tr
from ..core.panels import Panels
from ..core.polls import Polls
from ..core.service import MAX_VOLUME, Music, is_link
from ..core.views import COMPONENTS_V2, NO_PINGS
from ..wrapper import Player
from .base import MusicBundle

__all__ = ("PlaybackBundle",)

# People do not stop writing after every letter, so this waits until they do.
_TYPING = 0.3
# Discord stops waiting for the suggestions after 3 seconds.
_SUGGEST_TIMEOUT = 2


class PlaybackBundle(MusicBundle, name="Music", contexts=[rcrd.InteractionContextType.GUILD]):
    """Play music in a voice channel, and control it."""

    def __init__(self, music: Music, panels: Panels, polls: Polls) -> None:
        super().__init__(music, panels, polls)
        # The last suggestions that each user asked for.
        self._typing: dict[int, object] = {}

    async def send_panel(self, ctx: Context, player: Player) -> None:
        """Send the panel to the channel, which replaces the previous one."""
        message = await ctx.respond(
            components=await self.panels.build(player), flags=COMPONENTS_V2, allowed_mentions=NO_PINGS
        )
        await self.panels.attach(player, message)

    @group("music", "Play music in a voice channel", fallback="panel")
    async def music_group(self, ctx: Context) -> None:
        """Show the player, with buttons to control the music."""
        player = self.music.get(ctx.guild_id)
        await ctx.defer()
        await self.send_panel(ctx, player)

    @music_group.duet(name="play")
    async def play(
        self, ctx: Context, song: Annotated[str, Option(max_length=500)]
    ) -> None:
        """Play a song or a playlist, or add it to the queue.

        Parameters
        ----------
        song:
            What to search for, or a link
        """
        # This error is private, so it has to be before deferring.
        await self.music.channel_of(ctx.guild_id, ctx.author.id)
        if is_link(song):
            await self.play_link(ctx, song)
            return
        # Only whoever searches has to see the results.
        await ctx.defer(ephemeral=True)
        tracks = await self.music.find(song, views.CHOICES)
        await ctx.respond(
            components=views.choices(tracks, ctx.author.id, "play"),
            flags=COMPONENTS_V2,
            allowed_mentions=NO_PINGS,
            ephemeral=True,
        )

    async def play_link(self, ctx: Context, song: str) -> None:
        """Add a song that does not have to be chosen, and tell everyone."""
        await ctx.defer()
        result = await self.music.play(ctx.guild_id, ctx.author.id, song)
        player = self.music.get(ctx.guild_id)
        if player.panel is None:
            await self.send_panel(ctx, player)
            return
        self.panels.refresh(player)
        await ctx.respond(
            components=views.added(result), flags=COMPONENTS_V2, allowed_mentions=NO_PINGS
        )

    @play.autocomplete("song")
    async def suggest_songs(self, interaction: rcrd.Interaction, current: str) -> list[Choice]:
        current = current.strip()
        user = interaction.author
        if len(current) < 3 or user is None or current.startswith(("http:", "https:")):
            return []
        self._typing[user.id] = this = object()
        await asyncio.sleep(_TYPING)
        if self._typing.get(user.id) is not this:
            return []
        del self._typing[user.id]
        try:
            async with asyncio.timeout(_SUGGEST_TIMEOUT):
                result = await self.music.search(current)
        except Exception:  # there is nowhere to show it, and the command will explain it
            return []
        choices: dict[str, Choice] = {}
        for track in result.tracks[:10]:
            label = views.song_label(track)
            value = track.uri if track.uri and len(track.uri) <= 100 else label
            choices.setdefault(value, Choice(label, value))
        return list(choices.values())

    @music_group.duet(name="pause")
    async def pause(self, ctx: Context) -> None:
        """Pause the music."""
        player = await self.start(ctx)
        await self.music.pause(player, True)
        await self.done(ctx, player, tr("⏸️ Paused."))

    @music_group.duet(name="resume")
    async def resume(self, ctx: Context) -> None:
        """Continue the music after pausing it."""
        player = await self.start(ctx)
        await self.music.pause(player, False)
        await self.done(ctx, player, tr("▶️ Playing."))

    @music_group.duet(name="skip", aliases=("next",))
    async def skip(self, ctx: Context) -> None:
        """Play the next song."""
        player = await self.control(ctx)
        await self.run_or_vote(ctx, player, self.music.skip_action(player))

    @music_group.duet(name="previous", aliases=("back",))
    async def previous(self, ctx: Context) -> None:
        """Go back to the start of the song, or to the previous one."""
        player = await self.control(ctx)
        await self.run_or_vote(ctx, player, self.music.previous_action(player))

    @music_group.duet(name="volume")
    async def volume(
        self, ctx: Context, level: Annotated[int, Option(min_value=0, max_value=MAX_VOLUME)]
    ) -> None:
        """Change the volume for everyone.

        Parameters
        ----------
        level:
            From 0 to 200. The normal one is 100
        """
        player = await self.start(ctx)
        value = await self.music.set_volume(player, level)
        await self.done(ctx, player, tr("🔊 Volume: {value}%.", value=value))

    @music_group.duet(name="join")
    async def join(self, ctx: Context) -> None:
        """Bring the bot to your voice channel."""
        await ctx.defer(ephemeral=True)
        player = await self.music.join(ctx.guild_id, ctx.author.id)
        await self.done(ctx, player, tr("👋 I am in <#{channel}>.", channel=player.channel_id))

    @music_group.duet(name="stop", aliases=("leave", "disconnect"))
    async def stop(self, ctx: Context) -> None:
        """Stop the music, forget the queue and leave the channel."""
        player = await self.control(ctx)
        await self.run_or_vote(ctx, player, self.music.stop_action(player))
