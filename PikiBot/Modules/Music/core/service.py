"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# What the commands and the buttons do. Both use this, so they always behave the same way.
from __future__ import annotations

import asyncio
import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import lavalink
import rcrd

from ..wrapper import (
    AutoPlayMode,
    LavalinkClient,
    Player,
    QueueMode,
    ShuffleMode,
    VoiceClient,
)
from ..wrapper.player import has_listeners, resolve
from ..wrapper.settings import InactivitySettings
from . import views
from .errors import NOT_FOUND, NOTHING, Problem
from .i18n import N_, tr
from .polls import Action

if TYPE_CHECKING:
    from PikiBot.API import Bot

_log = logging.getLogger(__name__)
_P = rcrd.Permissions

# The first one with results is used. Nodes ignore the ones they do not have.
SOURCES = ("ytmsearch", "ytsearch", "scsearch")
MAX_QUEUE = 1000
MAX_VOLUME = 200
VOLUME_STEP = 10
# Before this, "previous" goes to the previous song. After it, it restarts the current one.
RESTART_AFTER = 5000
# Links that are longer do not fit in the menus of Discord.
MAX_LINK = 100
LOOPS = [QueueMode.NORMAL, QueueMode.LOOP_ALL, QueueMode.LOOP]


def is_link(text: str) -> bool:
    """Whether it can be loaded directly, instead of having to search for it."""
    return re.match(r"https?://\S+$", text.strip(), re.IGNORECASE) is not None


@dataclass(frozen=True)
class Added:
    """The songs that were added to the queue."""

    tracks: list[lavalink.AudioTrack]
    playlist: str | None
    started: bool
    position: int
    """The position of the first one in the queue, starting at 1."""
    wait: int
    """The milliseconds until the first one is played."""
    left_out: int


class Music:
    """Controls the players on behalf of the users."""

    def __init__(self, bot: Bot, client: LavalinkClient) -> None:
        self.bot = bot
        self.client = client
        self._joining: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    # ---- who can use it ---------------------------------------------------------------------

    def get(self, guild_id: int | None) -> Player:
        """Get the player of a server."""
        player = self.client.player_manager.get(guild_id) if guild_id is not None else None
        if player is None:
            raise Problem(tr(NOTHING))
        return player

    async def channel_of(self, guild_id: int | None, user_id: int) -> int:
        """Get the voice channel of a user, who has to be in one."""
        if guild_id is None:
            raise Problem(tr("Music only works in servers."))
        state: Any = await resolve(self.bot.cache.voice_state(guild_id, user_id))
        if state is None or state.channel_id is None:
            raise Problem(tr("Join a voice channel first."))
        return state.channel_id

    async def control(self, guild_id: int | None, user_id: int) -> Player:
        """Get the player of a server, for someone who has to be listening to it."""
        player = self.get(guild_id)
        state: Any = await resolve(self.bot.cache.voice_state(player.guild_id, user_id))
        if state is None or state.channel_id != player.channel_id:
            raise Problem(
                tr("Join <#{channel}> to control the music.", channel=player.channel_id)
            )
        return player

    # ---- joining ----------------------------------------------------------------------------

    async def join(self, guild_id: int | None, user_id: int) -> Player:
        """Join the voice channel of a user, or get the player if the bot is already there."""
        channel_id = await self.channel_of(guild_id, user_id)
        assert guild_id is not None
        async with self._joining[guild_id]:
            player = self.client.player_manager.get(guild_id)
            if player is not None:
                if player.channel_id == channel_id:
                    return player
                if await has_listeners(
                    self.bot, guild_id, player.channel_id, InactivitySettings()
                ):
                    raise Problem(
                        tr(
                            "I am already playing for other people in <#{channel}>.",
                            channel=player.channel_id,
                        )
                    )
                if player.voice is not None:
                    await player.voice.leave()
            return await self._connect(channel_id)

    async def _connect(self, channel_id: int) -> Player:
        self.client.get_best_node()  # there is no point in joining without one
        channel: Any = await resolve(self.bot.cache.channel(channel_id))
        if not isinstance(channel, (rcrd.VoiceChannel, rcrd.StageChannel)):
            raise Problem(tr("I cannot see your voice channel."))
        assert self.bot.user is not None
        allowed = await channel.fetch_permissions_for(self.bot.user.id)
        if not allowed & _P.ADMINISTRATOR:
            for permission, name in (
                (_P.VIEW_CHANNEL, N_("View Channel")),
                (_P.CONNECT, N_("Connect")),
                (_P.SPEAK, N_("Speak")),
            ):
                if not allowed & permission:
                    raise Problem(
                        tr(
                            "I need the **{permission}** permission in <#{channel}>.",
                            permission=tr(name),
                            channel=channel_id,
                        )
                    )
        try:
            voice = await channel.connect(cls=VoiceClient, self_deaf=True)
        except TimeoutError as error:
            raise Problem(
                tr("I could not join <#{channel}>. It may be full.", channel=channel_id)
            ) from error
        return voice.player

    # ---- songs ------------------------------------------------------------------------------

    async def search(self, query: str) -> lavalink.LoadResult:
        """Search in the available sources, or load a link."""
        query = query.strip()
        if is_link(query):
            return await self.client.search(query)
        failed = None
        for source in SOURCES:
            result = await self.client.search(query, source=source)
            if result.tracks:
                return result
            if result.error is not None:
                failed = result
        return failed or lavalink.LoadResult.empty()

    async def _load(self, query: str) -> lavalink.LoadResult:
        """The same as :meth:`search`, but there is always something in the result."""
        if not query.strip():
            raise Problem(tr("Write the name of a song, or paste a link."))
        result = await self.search(query)
        if result.error is not None:
            _log.info("Could not load %r: %s", query, result.error.message)
            raise Problem(tr("That song could not be loaded. Try another one."))
        if not result.tracks:
            raise Problem(tr(NOT_FOUND))
        return result

    async def find(self, query: str, limit: int) -> list[lavalink.AudioTrack]:
        """Find songs to choose from. The link of the chosen one is what has to be added."""
        found: dict[str, lavalink.AudioTrack] = {}
        for track in (await self._load(query)).tracks:
            if track.uri and is_link(track.uri) and len(track.uri) <= MAX_LINK:
                found.setdefault(track.uri, track)
        if not found:
            raise Problem(tr(NOT_FOUND))
        return list(found.values())[:limit]

    async def _find(
        self, query: str, user_id: int
    ) -> tuple[list[lavalink.AudioTrack], str | None]:
        result = await self._load(query)
        tracks, playlist = list(result.tracks), None
        if result.load_type is lavalink.LoadType.PLAYLIST:
            playlist = result.playlist_info.name or tr("Playlist")
            # The link of a song inside of a playlist starts from that song.
            tracks = tracks[max(result.playlist_info.selected_track, 0) :]
        else:
            tracks = tracks[:1]
        for track in tracks:
            track.extra["requester"] = user_id
        return tracks, playlist

    async def play(self, guild_id: int | None, user_id: int, query: str) -> Added:
        """Add a song or a playlist, and join the channel of the user if needed."""
        await self.channel_of(guild_id, user_id)
        tracks, playlist = await self._find(query, user_id)
        return await self._put(await self.join(guild_id, user_id), tracks, playlist)

    async def add(self, guild_id: int, user_id: int, query: str) -> Added:
        """Like :meth:`play`, but whoever asks for it can be out of the channel of the bot."""
        if self.client.player_manager.get(guild_id) is None:
            return await self.play(guild_id, user_id, query)
        found = await self._find(query, user_id)
        return await self._put(self.get(guild_id), *found)

    @staticmethod
    async def _put(
        player: Player, tracks: list[lavalink.AudioTrack], playlist: str | None
    ) -> Added:
        room = MAX_QUEUE - len(player.queue)
        if room <= 0:
            raise Problem(tr("The queue is full. It can have up to {n} songs.", n=MAX_QUEUE))
        kept = tracks[:room]
        index = len(player.queue)
        wait = player.remaining + player.queue.duration_until(index)
        started = await player.add(kept)
        return Added(kept, playlist, started, index + 1, wait, len(tracks) - len(kept))

    # ---- playback ---------------------------------------------------------------------------

    async def pause(self, player: Player, value: bool | None = None) -> bool:
        """Pause or resume. By default, this changes to the other one."""
        self._require_track(player)
        value = not player.paused if value is None else value
        await player.pause(value)
        return value

    async def skip(self, player: Player) -> lavalink.AudioTrack | None:
        """Play the next song, also if the current one is being repeated."""
        self._require_track(player)
        player.paused = False  # the next one starts playing
        return await player.skip(force=True)

    def goes_back(self, player: Player) -> bool:
        """Whether "previous" changes the song, instead of restarting the current one."""
        current = player.current
        return current is None or (
            bool(player.queue.history)
            and (player.position <= RESTART_AFTER or current.is_stream)
        )

    async def previous(
        self, player: Player, *, change: bool | None = None
    ) -> lavalink.AudioTrack:
        """Play the previous song, or restart the current one if it is not at the beginning.

        ``change`` is the result of :meth:`goes_back` when it was decided before.
        """
        current = player.current
        change = self.goes_back(player) if change is None else change
        if current is not None and not change:
            if not current.is_seekable:
                raise Problem(tr("This song cannot be restarted."))
            await player.seek(0)
            return current
        player.paused = False
        return await player.previous()

    async def set_volume(self, player: Player, value: int) -> int:
        """Set the volume, limited to the allowed values."""
        value = min(max(value, 0), MAX_VOLUME)
        await player.set_volume(value)
        return value

    async def stop(self, player: Player) -> None:
        """Forget the queue and leave the channel."""
        if player.voice is not None:
            await player.voice.leave()

    @staticmethod
    def _require_track(player: Player) -> lavalink.AudioTrack:
        if player.current is None:
            raise Problem(tr(NOTHING))
        return player.current

    # ---- what may need votes ----------------------------------------------------------------

    def skip_action(self, player: Player) -> Action:
        track = self._require_track(player)

        async def run() -> str:
            new = await self.skip(player)
            if new is None:
                return tr("⏭️ There are no more songs.")
            return tr("⏭️ Playing {song}.", song=views.link(new))

        return Action("skip", "skip", tr("skip {song}", song=views.link(track)), run)

    def previous_action(self, player: Player) -> Action:
        change, history = self.goes_back(player), player.queue.history
        if change and not history:
            raise Problem(tr("There are no songs before this one."))

        async def run() -> str:
            track = await self.previous(player, change=change)
            return tr("⏮️ Playing {song}.", song=views.link(track))

        title = (
            tr("go back to {song}", song=views.link(history[-1]))
            if change
            else tr("restart the song")
        )
        return Action(f"previous:{change}", "previous", title, run)

    def jump_action(self, player: Player, index: int) -> Action:
        track = player.queue[index]

        async def run() -> str:
            # The queue may have changed during the vote.
            found = next((i for i, other in enumerate(player.queue) if other is track), None)
            if found is None:
                raise Problem(tr("That song is not in the queue anymore."))
            return tr("▶️ Playing {song}.", song=views.link(await self.jump(player, found)))

        title = tr("play {song} now", song=views.link(track))
        return Action(f"jump:{id(track)}", "skip", title, run)

    def stop_action(self, player: Player) -> Action:
        async def run() -> str:
            await self.stop(player)
            return tr("⏹️ The music ended.")

        return Action("stop", "skip", tr("stop the music"), run)

    # ---- queue ------------------------------------------------------------------------------

    def find_index(self, player: Player, position: int, identifier: str | None = None) -> int:
        """Get the index of a song from its position, starting at 1.

        With an identifier, the song is found even if the queue changed since it was shown.
        """
        index, queue = position - 1, player.queue
        if identifier is None:
            if 0 <= index < len(queue):
                return index
            raise Problem(
                tr("There is no song number {position} in the queue.", position=position)
            )
        if 0 <= index < len(queue) and queue[index].identifier.startswith(identifier):
            return index
        for other, track in enumerate(queue):
            if track.identifier.startswith(identifier):
                return other
        raise Problem(tr("That song is not in the queue anymore."))

    async def jump(self, player: Player, index: int) -> lavalink.AudioTrack:
        """Play a song of the queue now. The others stay."""
        player.paused = False
        return await player.skip_to(index)

    def toggle_shuffle(self, player: Player, value: bool | None = None) -> bool:
        """Play the queue in a random order, or in its own."""
        queue = player.queue
        if value is None:
            value = queue.shuffle_mode is not ShuffleMode.PERSISTENT
        queue.shuffle_mode = ShuffleMode.PERSISTENT if value else ShuffleMode.DEFAULT
        return value

    def set_loop(self, player: Player, mode: QueueMode | None = None) -> QueueMode:
        """Change what is repeated. By default, this chooses the next mode."""
        queue = player.queue
        if mode is None:
            mode = LOOPS[(LOOPS.index(queue.mode) + 1) % len(LOOPS)]
        queue.mode = mode
        return mode

    def toggle_autoplay(self, player: Player, value: bool | None = None) -> bool:
        """Choose whether to play related songs when the queue ends."""
        settings = player.autoplay_settings
        if value is None:
            value = settings.mode is AutoPlayMode.DISABLED
        settings.mode = AutoPlayMode.ENABLED if value else AutoPlayMode.DISABLED
        if not value:
            player.queue._autoplay_items.clear()
        return value
