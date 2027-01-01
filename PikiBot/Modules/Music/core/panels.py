"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# There is one panel for each player. It is a normal message, which is edited when something changes.
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from time import monotonic
from typing import TYPE_CHECKING, Any

import lavalink
import rcrd

from ..wrapper import (
    LavalinkClient,
    Player,
    PlayerClosedEvent,
    PlayerRestoredEvent,
    TrackSkippedEvent,
)
from . import messages, views
from .i18n import language_of, tr
from .store import Settings
from .views import COMPONENTS_V2, NO_PINGS, Parts

if TYPE_CHECKING:
    from PikiBot.API import Bot, DatabaseEvent

_log = logging.getLogger(__name__)

# How often the progress bar moves.
REFRESH = 15
# Several things can change at once, such as when a song ends and another one starts.
DELAY = 0.7
NOTICE_TIME = 60


def _data(parts: Parts) -> list[Any]:
    return [part.to_dict() for part in parts]


class Panels:
    """Keeps the panels of the players up to date."""

    def __init__(self, bot: Bot, client: LavalinkClient, settings: Settings) -> None:
        self.bot = bot
        self.client = client
        self.settings = settings
        settings.on_change(self._on_settings)
        self._wake: dict[int, asyncio.Event] = {}
        self._tasks: dict[int, asyncio.Task[None]] = {}
        self._shown: dict[int, list[Any]] = {}
        self._notices: dict[int, tuple[str, float]] = {}
        """The song that could not be played in each server, and when."""
        self._songs: dict[int, str] = {}
        self._stopped = False
        self.on_refresh: Callable[[int], None] | None = None
        """Called when something that the panels show may have changed, also without a panel."""
        client.add_event_hook(self._on_song, event=lavalink.TrackStartEvent)
        for event in (lavalink.QueueEndEvent, PlayerRestoredEvent):
            client.add_event_hook(self._on_change, event=event)
        client.add_event_hook(self._on_failure, event=TrackSkippedEvent)
        client.add_event_hook(self._on_close, event=PlayerClosedEvent)

    async def stop(self) -> None:
        """Stop updating the panels. They stay as they are, as the bot may continue the players."""
        self._stopped = True
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # ---- events -----------------------------------------------------------------------------

    async def _on_change(self, event: Any) -> None:
        self.refresh(event.player)

    async def _on_song(self, event: lavalink.TrackStartEvent) -> None:
        player: Any = event.player
        options = (await self.settings.get(player.guild_id)).panel
        if options.repost and self._is_old(player):
            await asyncio.sleep(DELAY)
            # Whoever added the song could have sent another one meanwhile.
            if self._is_old(player):
                await self._repost(player)
                return
        self.refresh(player)

    def _is_old(self, player: Player) -> bool:
        """Whether the panel was sent with another song. A repeated one does not count."""
        track = player.current
        sent = self._songs.setdefault(player.guild_id, track.identifier) if track else None
        return player.panel is not None and track is not None and sent != track.identifier

    async def _repost(self, player: Player) -> None:
        """Send the panel again, so that it is the last message of the channel."""
        if self._stopped or player.panel is None or player.current is None:
            return
        before = self._songs.get(player.guild_id)
        self._songs[player.guild_id] = player.current.identifier
        channel = rcrd.Channel.from_dict(
            {"id": str(player.panel[0]), "type": int(rcrd.ChannelType.GUILD_TEXT)}, self.bot.http
        )
        try:
            message = await self._send(channel, await self.build(player))
        except rcrd.HTTPException as error:
            _log.debug("Could not send a panel again: %r", error)
            if before is not None:
                self._songs[player.guild_id] = before
            self.refresh(player)
            return
        await self.attach(player, message)

    @staticmethod
    async def _send(channel: Any, parts: Parts) -> Any:
        return await channel.send(
            components=parts, flags=COMPONENTS_V2, allowed_mentions=NO_PINGS
        )

    def _on_settings(self, event: DatabaseEvent) -> None:
        for player in list(self.client.players.values()):
            if event.guild_id in (None, player.guild_id):
                self.refresh(player)

    async def _on_failure(self, event: TrackSkippedEvent) -> None:
        title = views.escape(views.cut(event.track.title, 80))
        self._notices[event.player.guild_id] = (title, monotonic())
        self.refresh(event.player)

    async def _on_close(self, event: PlayerClosedEvent) -> None:
        if self._stopped or self.client.player_manager.get(event.guild_id) is not None:
            return
        self._notices.pop(event.guild_id, None)
        self._shown.pop(event.guild_id, None)
        self._songs.pop(event.guild_id, None)
        if (task := self._tasks.pop(event.guild_id, None)) is not None:
            task.cancel()
        if event.panel is not None:
            with await language_of(self.bot, event.guild_id):
                parts = views.ended()
            await self._edit(event.panel, parts)

    # ---- showing ----------------------------------------------------------------------------

    async def build(self, player: Player) -> Parts:
        """Create the content of the panel, which is considered to be shown."""
        title, since = self._notices.get(player.guild_id, ("", 0.0))
        options = (await self.settings.get(player.guild_id)).panel
        with await language_of(self.bot, player.guild_id):
            notice = None
            if title and monotonic() - since < NOTICE_TIME:
                notice = tr("⚠️ {song} could not be played.", song=title)
            parts = views.player_panel(player, notice, options)
        self._shown[player.guild_id] = _data(parts)
        return parts

    async def attach(self, player: Player, message: Any) -> None:
        """Use a message that was just sent as the panel, and delete the previous one."""
        if message is None:
            return
        old, player.panel = player.panel, (message.channel_id, message.id)
        if player.current is not None:
            self._songs[player.guild_id] = player.current.identifier
        self.refresh(player)
        if old is not None and old != player.panel:
            try:
                await messages.partial(self.bot.http, *old).delete()
            except rcrd.HTTPException as error:
                _log.debug("Could not delete a panel: %r", error)

    async def respond(self, interaction: rcrd.Interaction, player: Player) -> None:
        """Update the panel that has the button that was used."""
        message = interaction.message
        if message is not None:
            # It could be one from before the bot was restarted.
            player.panel = (message.channel_id, message.id)
        await interaction.edit_original_response(
            components=await self.build(player), flags=COMPONENTS_V2, allowed_mentions=NO_PINGS
        )
        self.refresh(player)

    def refresh(self, player: Player) -> None:
        """Update the panel soon, if there is one."""
        guild_id = player.guild_id
        if self.on_refresh is not None:
            self.on_refresh(guild_id)
        if self._stopped or player.panel is None:
            return
        self._wake.setdefault(guild_id, asyncio.Event()).set()
        if guild_id not in self._tasks:
            task = asyncio.create_task(self._run(guild_id), name=f"music-panel-{guild_id}")
            self._tasks[guild_id] = task

    async def _run(self, guild_id: int) -> None:
        wake = self._wake[guild_id]
        try:
            while True:
                player = self.client.player_manager.get(guild_id)
                if player is None or player.panel is None:
                    return
                track = player.current
                moving = player.is_playing and track is not None and not track.is_stream
                try:
                    async with asyncio.timeout(REFRESH if moving else None):
                        await wake.wait()
                    await asyncio.sleep(DELAY)
                except TimeoutError:
                    pass
                wake.clear()
                await self._update(player)
        except Exception:
            _log.exception("The panel of %d stopped", guild_id)
        finally:
            if self._tasks.get(guild_id) is asyncio.current_task():
                del self._tasks[guild_id]

    async def _update(self, player: Player) -> None:
        panel = player.panel
        if panel is None or self.client.player_manager.get(player.guild_id) is not player:
            return
        before = self._shown.get(player.guild_id)
        parts = await self.build(player)
        if before == self._shown[player.guild_id]:
            return
        if not await self._edit(panel, parts) and player.panel == panel:
            player.panel = None

    async def _edit(self, panel: tuple[int, int], parts: Parts) -> bool:
        """Edit a panel. Returns whether it still exists."""
        try:
            await messages.edit(self.bot.http, panel, parts)
        except (rcrd.NotFound, rcrd.Forbidden):
            return False
        except rcrd.HTTPException as error:
            _log.warning("Could not update a panel: %r", error)
        return True
