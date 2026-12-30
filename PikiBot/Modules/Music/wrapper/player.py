"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344

Based on SonoLink, (c) Copyright 2026-present SonoLink Development Team, Apache License 2.0.
"""
from __future__ import annotations

import asyncio
import copy
import logging
from contextlib import suppress
from inspect import isawaitable
from time import monotonic
from typing import TYPE_CHECKING, Any

import aiohttp
import lavalink

from .enums import AutoPlayMode, InactivityMode, SearchProvider
from .errors import NotConnected, QueueEmpty
from .events import PlayerClosedEvent, PlayerRestoredEvent, TrackSkippedEvent
from .queue import Queue
from .snapshot import FilterSnapshot, PlaybackSnapshot, PlayerSnapshot, TrackSnapshot

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import rcrd

    from PikiBot.API import Bot

    from .client import LavalinkClient, VoiceClient
    from .settings import InactivitySettings

_log = logging.getLogger(__name__)

NODE_ERRORS = (lavalink.LavalinkError, aiohttp.ClientError, TimeoutError, OSError)
"""What a request to a node can raise."""

MAX_FAILOVER_ATTEMPTS = 3

# A track that ends this many milliseconds before its duration was cut by the node.
CUT_MARGIN = 5000
# Other versions of a song can be a bit shorter, so these cuts are only checked once.
CLEAR_CUT = 30_000
# After playing this, a cut is a new problem and not the same one again.
PROGRESS = 5000
MAX_CUTS = 3

# Discord ended the call, so rcrd disconnects the player.
_CALL_ENDED = (4014, 4022)

_PROVIDERS = {
    "youtube": SearchProvider.YOUTUBE,
    "spotify": SearchProvider.SPOTIFY,
    "deezer": SearchProvider.DEEZER,
}


def _is_node_failure(error: BaseException) -> bool:
    """Whether another node could work. If not, the request is what is wrong."""
    if isinstance(error, lavalink.RequestError):
        # 404 means that the node forgot the session.
        return error.status == 404 or error.status >= 500
    return not isinstance(error, (lavalink.LoadError, lavalink.InvalidTrack))


async def resolve[T](value: Awaitable[T] | T) -> T:
    """Get a value from the cache of the bot, which can be asynchronous."""
    return await value if isawaitable(value) else value


async def has_listeners(
    bot: Bot, guild_id: int, channel_id: int | None, settings: InactivitySettings
) -> bool:
    """Whether somebody in a voice channel keeps the player in it."""
    me = bot.user.id if bot.user is not None else None
    for state in await resolve(bot.cache.voice_states(guild_id)):
        if state.channel_id != channel_id or state.user_id == me:
            continue
        if settings.mode is InactivityMode.ONLY_SELF:
            return True
        if settings.mode is InactivityMode.IGNORED_USERS:
            if state.user_id in settings.user_ids:
                return True
            continue
        member = state.member or await resolve(bot.cache.member(guild_id, state.user_id))
        # Somebody who is not cached could be a person, so the bot stays.
        if member is None or member.user is None or not member.user.bot:
            return True
    return False


class Player(lavalink.BasePlayer):
    """Plays the music of a server, and keeps everything needed to continue in another node.

    Get it with :attr:`VoiceClient.player`. It is created when the bot joins a voice channel.
    """

    client: LavalinkClient

    def __init__(self, guild_id: int, node: lavalink.Node) -> None:
        client: LavalinkClient = node.manager.client
        # The base class sets `current`, which is stored in the queue.
        self.queue = Queue(history_settings=copy.copy(client.history_settings))
        super().__init__(guild_id, node)

        self.autoplay_settings = copy.copy(client.autoplay_settings)
        self.inactivity_settings = copy.deepcopy(client.inactivity_settings)
        self.voice: VoiceClient | None = None
        self.volume = 100
        self.paused = False
        self.filters: dict[type[lavalink.Filter[Any]], lavalink.Filter[Any]] = {}

        self.panel: tuple[int, int] | None = None
        """The channel and the message where the bot shows the player."""

        self._end_time: int | None = None
        self._last_position = 0
        self._last_update = 0.0
        # Where the node started to play the track, and the ones that cut it since then.
        self._started_at = 0
        self._cuts = 0
        self._cut_by: set[str] = set()
        self._seeds: set[str] = set()
        self._inactivity_task: asyncio.Task[None] | None = None
        self._leave_task: asyncio.Task[None] | None = None

        # Requests wait for a migration to end, so that they are not sent to the old node.
        self._lock = asyncio.Lock()
        self._advance_lock = asyncio.Lock()
        self._interrupted = False

    def __repr__(self) -> str:
        return f"<Player guild_id={self.guild_id} node={self.node.name!r} current={self.current}>"

    @property
    def current(self) -> lavalink.AudioTrack | None:
        """The track that is being played, also if it is paused."""
        return self.queue._current_track

    @current.setter
    def current(self, track: lavalink.AudioTrack | None) -> None:
        # Lavalink.py also sets this when a track starts.
        self.queue._current_track = track

    @property
    def is_playing(self) -> bool:
        """Whether there is a track, and it is not paused."""
        return self.current is not None and not self.paused

    @property
    def position(self) -> int:
        """The estimated position of the current track, in milliseconds."""
        track = self.current
        if track is None:
            return 0
        position = self._last_position
        if not self.paused and not self._interrupted and self._last_update:
            position += int((monotonic() - self._last_update) * 1000)
        return position if track.is_stream else min(position, track.duration)

    @property
    def remaining(self) -> int:
        """The milliseconds left of the current track. This is 0 for streams."""
        track = self.current
        if track is None or track.is_stream:
            return 0
        return track.duration - self.position

    # ---- playback ---------------------------------------------------------------------------

    async def play(
        self,
        track: lavalink.AudioTrack,
        /, *,
        start: int = 0,
        end: int | None = None,
        volume: int | None = None,
        paused: bool | None = None,
    ) -> lavalink.AudioTrack:
        """Play a track now. The current one is added to the history.

        Parameters
        ----------
        track: :class:`lavalink.AudioTrack`
            The track to play.
        start: :class:`int`
            The position to start at, in milliseconds.
        end: :class:`int` | :data:`None`
            The position to stop at, in milliseconds.
        volume: :class:`int` | :data:`None`
            The new volume, from 0 to 1000.
        paused: :class:`bool` | :data:`None`
            Whether to start paused. By default, this does not change.
        """
        volume = self.volume if volume is None else volume
        paused = self.paused if paused is None else paused
        options: dict[str, Any] = {} if end is None else {"end_time": end}

        async with self._lock:
            # The event of the new track can be received before the response.
            previous = self.current
            response = await self._request(
                lambda: self.play_track(
                    track, start_time=start, volume=volume, pause=paused, **options
                )
            )
            if response is None:
                raise lavalink.LoadError(f"{track!r} could not be loaded")

            self.queue._current_track = previous
            self.queue._set_current(track)
            self.volume = volume
            self.paused = paused
            self._end_time = end
            self._begin(start)

        await self.check_inactivity()
        return track

    async def add(self, tracks: list[lavalink.AudioTrack], /) -> bool:
        """Add tracks to the queue, and start playing if there was nothing.

        Returns whether it started.
        """
        self.queue.put(tracks)
        async with self._advance_lock:
            if self.current is not None:
                return False
            self.paused = False
            return await self._advance() is not None

    async def stop(self, *, clear_queue: bool = False, clear_history: bool = False) -> None:
        """Stop the current track, without playing the next one."""
        await self._update(encoded_track=None)
        self._next = None
        self.queue._set_current(None)
        self._end_time = None
        self._set_position(0)
        if clear_queue:
            self.queue.clear()
            self.queue._autoplay_items.clear()
        if clear_history:
            self.queue.history.clear()
        await self.check_inactivity()

    async def skip(
        self,
        *,
        key: Callable[[lavalink.AudioTrack], Any] | None = None,
        force: bool = False,
    ) -> lavalink.AudioTrack | None:
        """Play the next track. If there are no more, stop and return ``None``.

        See :meth:`Queue.get` for ``key``. The same track is played again if the queue is in the
        ``LOOP`` mode, unless ``force`` is used.
        """
        async with self._advance_lock:
            track = await self._advance(key=key, repeat=not force)
            if track is None:
                await self.stop()
                self.client._dispatch_event(lavalink.QueueEndEvent(self))
            return track

    async def skip_to(self, index: int, /) -> lavalink.AudioTrack:
        """Play the track at an index of the queue. The ones before it stay in the queue."""
        async with self._advance_lock:
            return await self.play(self.queue.pop_at(index))

    async def previous(self) -> lavalink.AudioTrack:
        """Play the last track of the history. The current one will be the next."""
        async with self._advance_lock:
            return await self.play(self.queue.previous())

    async def pause(self, value: bool = True, /) -> None:
        """Pause or resume the current track."""
        await self._update(paused=value)
        self._set_position(self.position)
        self.paused = value

    async def resume(self) -> None:
        """Resume the current track."""
        await self.pause(False)

    async def seek(self, position: int, /) -> None:
        """Go to a position of the current track, in milliseconds."""
        await self._update(position=position)
        self._begin(position)

    async def set_volume(self, value: int, /) -> None:
        """Set the volume, from 0 to 1000. 100 does not change the audio."""
        await self._update(volume=value)
        self.volume = value

    async def set_filters(
        self, *filters: lavalink.Filter[Any], replace: bool = False, seek: bool = False
    ) -> None:
        """Apply audio filters. A filter replaces another one of the same type.

        Parameters
        ----------
        *filters: :class:`lavalink.Filter`
            The filters to apply.
        replace: :class:`bool`
            Whether to remove the ones applied before.
        seek: :class:`bool`
            Whether to hear the change now, instead of after the audio that is already buffered.
        """
        applied = {} if replace else self.filters.copy()
        applied.update({type(item): item for item in filters})
        options = {"position": self.position} if seek and self.current else {}
        await self._update(filters=list(applied.values()), **options)
        self.filters = applied

    async def clear_filters(self, *, seek: bool = False) -> None:
        """Remove every filter."""
        await self.set_filters(replace=True, seek=seek)

    async def _update(self, **options: Any) -> None:
        async with self._lock:
            await self._request(
                lambda: self.node.update_player(guild_id=self._internal_id, **options)
            )

    def _set_position(self, position: int) -> None:
        self._last_position = position
        self._last_update = monotonic()

    def _begin(self, position: int) -> None:
        """Somebody chose this position, so what happened before does not matter."""
        self._set_position(position)
        self._started_at = position
        self._cuts = 0
        self._cut_by.clear()

    async def _advance(
        self,
        *,
        key: Callable[[lavalink.AudioTrack], Any] | None = None,
        repeat: bool = True,
    ) -> lavalink.AudioTrack | None:
        try:
            track = self.queue.get(key=key, repeat=repeat)
        except QueueEmpty:
            track = await self._discover()
        if track is not None:
            # If the node fails now, the next one starts this track from the beginning.
            self._end_time = None
            self._set_position(0)
            await self.play(track)
        return track

    async def _discover(self) -> lavalink.AudioTrack | None:
        """Find tracks related to the last one, if AutoPlay is enabled."""
        settings = self.autoplay_settings
        if settings.mode is AutoPlayMode.DISABLED:
            return None

        seed = self.current or (self.queue.history[-1] if self.queue.history else None)
        if seed is None:
            return None
        provider = settings.provider or _PROVIDERS.get(seed.source_name)
        if provider is None:
            _log.debug("AutoPlay does not support the source %r", seed.source_name)
            return None

        if len(self._seeds) > settings.max_seeds:
            self._seeds.clear()
        self._seeds.add(seed.identifier)

        try:
            result = await self.client.search(
                provider.value.format(identifier=seed.identifier), source=None
            )
        except NODE_ERRORS:
            _log.exception("AutoPlay failed in the server %d", self.guild_id)
            return None

        # Somebody may have added a track in the meantime.
        if self.queue:
            return self.queue.get()

        limit = settings.discovery_count if settings.mode is AutoPlayMode.ENABLED else 1
        found = [t for t in result.tracks if t.identifier not in self._seeds][: max(limit, 1)]
        if not found:
            return None
        for track in found:
            track.extra["autoplay"] = True
            self._seeds.add(track.identifier)
        self.queue.put_autoplay(found[1:])
        return found[0]

    # ---- snapshots --------------------------------------------------------------------------

    def create_snapshot(self) -> PlayerSnapshot:
        """Get the state of the player. Use :meth:`load_snapshot` to continue from it."""
        if self.channel_id is None:
            raise NotConnected("The player is not in a voice channel.")
        return PlayerSnapshot(
            channel_id=self.channel_id,
            playback=self._create_playback_snapshot(),
            queue=self.queue.create_snapshot(),
            autoplay_settings=copy.copy(self.autoplay_settings),
            inactivity_settings=copy.deepcopy(self.inactivity_settings),
            seeds=self._seeds.copy(),
            panel=self.panel,
        )

    async def load_snapshot(self, snapshot: PlayerSnapshot) -> None:
        """Replace the state of the player, and continue playing from it.

        This does not change the voice channel.
        """
        playback = snapshot.playback
        async with self._advance_lock, self._lock:
            self.queue.load_snapshot(snapshot.queue)
            self.current = playback.track.to_track() if playback.track else None
            self.autoplay_settings = copy.copy(snapshot.autoplay_settings)
            self.inactivity_settings = copy.deepcopy(snapshot.inactivity_settings)
            self._seeds = snapshot.seeds.copy()
            self.panel = snapshot.panel
            self.volume = playback.volume
            self.paused = playback.paused
            self.filters = {type(item): item for item in playback.to_filters()}
            self._end_time = playback.end_time
            self._next = None
            self._set_position(playback.position)
            await self._request(lambda: self._send_playback(self.node, playback))
            self._begin(playback.position)
        self.client._dispatch_event(PlayerRestoredEvent(self))
        await self.check_inactivity()

    def _create_playback_snapshot(self) -> PlaybackSnapshot:
        return PlaybackSnapshot(
            track=TrackSnapshot.of(self.current) if self.current else None,
            position=self.position,
            end_time=self._end_time,
            volume=self.volume,
            paused=self.paused,
            filters=[FilterSnapshot.of(item) for item in self.filters.values()],
        )

    # ---- nodes ------------------------------------------------------------------------------

    async def move_to(self, node: lavalink.Node, /) -> None:
        """Continue in another node, from the same position.

        If the new node fails, the player goes back to the old one and the exception is raised.
        """
        async with self._lock:
            if node is not self.node or self._interrupted:
                await self._transfer(node)

    async def _transfer(self, node: lavalink.Node) -> None:
        old = self.node
        can_go_back = old is not node and old.available and not self._interrupted
        if isinstance(self.current, lavalink.DeferredAudioTrack) and not self.current.track:
            self.current.track = await self.current.load(self.client)
        snapshot = self._create_playback_snapshot()

        # From now on, the events of the old node are ignored.
        self.node = node
        try:
            await self._send_playback(node, snapshot)
        except BaseException:
            self.node = old
            self._set_position(snapshot.position)
            if old is not node:
                await self._destroy_on(node)
            if can_go_back:
                # Discord may have closed the voice connection of the old node.
                with suppress(*NODE_ERRORS):
                    await self._send_playback(old, snapshot)
            raise

        self._interrupted = False
        self._set_position(snapshot.position)
        if old is not node and old.available:
            await self._destroy_on(old)

        if self.client.player_manager.get(self.guild_id) is not self:
            # The bot left the channel in the meantime.
            await self._destroy_on(node)
            return
        if old is not node:
            _log.info("Moved the player of %d from %r to %r", self.guild_id, old.name, node.name)
            self.client._dispatch_event(lavalink.NodeChangedEvent(self, old, node))

    async def _send_playback(self, node: lavalink.Node, snapshot: PlaybackSnapshot) -> None:
        options = snapshot.to_options()
        if self._voice_state:
            # Lavalink connects to voice before playing, so a single request is enough.
            options["voice_state"] = self._voice_state
        await node.update_player(guild_id=self._internal_id, **options)

    async def _fail_over(self, nodes: list[lavalink.Node]) -> bool:
        """Move to the first node that works. Returns whether there was one."""
        for node in nodes[:MAX_FAILOVER_ATTEMPTS]:
            try:
                await self._transfer(node)
            except NODE_ERRORS as error:
                _log.warning(
                    "Could not move the player of %d to %r: %r",
                    self.guild_id, node.name, error,
                )
            else:
                return True
        return False

    async def _request[T](self, send: Callable[[], Awaitable[T]]) -> T:
        """Send something to the node. If the node is what fails, try again in another one."""
        try:
            return await send()
        except NODE_ERRORS as error:
            if self._interrupted or not _is_node_failure(error):
                raise
            _log.warning("The node %r failed: %r", self.node.name, error)
            others = [node for node in self.client.get_ready_nodes() if node is not self.node]
            if not await self._fail_over(others):
                raise
        return await send()

    async def _destroy_on(self, node: lavalink.Node) -> None:
        try:
            await node.destroy_player(self._internal_id)
        except NODE_ERRORS as error:
            _log.debug("Could not remove a player from %r: %r", node.name, error)

    async def node_unavailable(self) -> None:
        """Remember the position. Lavalink.py calls this when the node disconnects."""
        self._last_position = self.position
        self._interrupted = True

    async def change_node(self, node: lavalink.Node) -> None:
        """Recover from a node that disconnected. Use :meth:`move_to` to choose a node.

        Lavalink.py calls this with the best node, or with the first one that connects. This tries
        others if it fails, and never raises because the rest of the players are moved after it.
        """
        async with self._lock:
            if self.client.player_manager.get(self.guild_id) is not self:
                return
            if node is self.node and not self._interrupted:
                return
            others = [n for n in self.client.get_ready_nodes() if n not in (node, self.node)]
            if not await self._fail_over([node, *others]):
                # The client tries again when a node connects.
                self._interrupted = True

    async def connect_voice(self, info: rcrd.VoiceConnectionInfo, channel_id: int) -> None:
        """Send the voice server to the node. This is also used when Discord changes it."""
        async with self._lock:
            self.channel_id = channel_id
            self._voice_state = {
                "token": info.token,
                "endpoint": info.endpoint,
                "sessionId": info.session_id,
                "channelId": str(channel_id),
            }
            if self._interrupted or not self.node.available:
                await self._transfer(self.client.get_best_node(info.endpoint))
            else:
                await self._request(
                    lambda: self.node.update_player(
                        guild_id=self._internal_id, voice_state=self._voice_state
                    )
                )
        await self.check_inactivity()

    # ---- events -----------------------------------------------------------------------------

    async def update_state(self, state: lavalink.RawPlayerState) -> None:
        """Synchronize the position. Lavalink.py calls this every few seconds."""
        # Until voice is connected, Lavalink says that the position is 0. It also does it when the
        # track has just ended, and then it would look like it did not play.
        position = state.get("position", 0)
        if state.get("connected") and not self._interrupted and (position or not self._last_position):
            self._set_position(position)

    async def handle_event(self, event: lavalink.Event) -> None:
        """Play the next track when one ends. Lavalink.py calls this for every event."""
        try:
            if isinstance(event, lavalink.TrackStuckEvent):
                # Nothing was heard since the last position that the node sent.
                await self._on_track_end("stuck", self._last_position)
            elif isinstance(event, lavalink.TrackExceptionEvent):
                # The event of the end comes after this one.
                _log.warning(
                    "The node %r could not play %r: %s (%s)",
                    self.node.name, event.track.title, event.message, event.cause,
                )
            elif isinstance(event, lavalink.TrackEndEvent) and event.reason.may_start_next():
                await self._on_track_end(event.reason.value, self.position)
            elif isinstance(event, lavalink.WebSocketClosedEvent):
                if event.code not in _CALL_ENDED and not event.by_remote and self._voice_state:
                    await self._update(voice_state=self._voice_state)
        except NODE_ERRORS as error:
            _log.exception("The player of %d could not continue", self.guild_id)
            self.client._dispatch_event(lavalink.PlayerErrorEvent(self, error))

    async def _on_track_end(self, reason: str, position: int) -> None:
        track, failed = self.current, reason != lavalink.EndReason.FINISHED.value
        if not failed and self._advance_lock.locked():
            # Somebody skipped it just before it ended.
            return
        async with self._advance_lock:
            if self.current is not track:
                # Somebody skipped it meanwhile, and the new one has nothing to do with this.
                return
            if track is not None and await self._resume(track, reason, position):
                return
            if failed:
                # It is not added to the history, and repeating it would fail forever.
                self.current = None
                if track is not None:
                    self.client._dispatch_event(TrackSkippedEvent(self, track))
            if await self._advance() is not None:
                return
            self.queue._set_current(None)
            self._set_position(0)
        self.client._dispatch_event(lavalink.QueueEndEvent(self))
        await self.check_inactivity()

    async def _resume(self, track: lavalink.AudioTrack, reason: str, position: int) -> bool:
        """Continue a track that a node cut, in another one if possible. Returns whether it did."""
        failed = reason != lavalink.EndReason.FINISHED.value
        missing = 0
        if not track.is_stream:
            missing = min(self._end_time or track.duration, track.duration) - position
        if not failed and missing <= CUT_MARGIN:
            return False
        if self._last_position <= self._started_at:
            # The node never said that it was playing, so it was still loading.
            position = self._started_at
        if not track.is_seekable and not track.is_stream and position > CUT_MARGIN:
            return False  # it would start again from the beginning

        if position - self._started_at >= PROGRESS:
            self._cuts = 0
            self._cut_by.clear()
        self._cuts += 1
        self._cut_by.add(self.node.name)
        self.client.report_cut(self.node)
        _log.warning(
            "The node %r cut %r at %d of %d ms (%s)",
            self.node.name, track.title, position, track.duration, reason,
        )
        if self._cuts > (MAX_CUTS if failed or missing > CLEAR_CUT else 1):
            return False
        nodes = [node for node in self.client.get_ready_nodes() if node.name not in self._cut_by]
        if not nodes and self._cuts == 1:
            nodes = [self.node]
        async with self._lock:
            self._set_position(position)
            if not await self._fail_over(nodes):
                return False
            self._started_at = position
        return True

    # ---- inactivity -------------------------------------------------------------------------

    async def check_inactivity(self) -> None:
        """Start or cancel the timer to leave the channel, depending on who is in it."""
        timeout = self.inactivity_settings.timeout
        if timeout is None or (
            self.current is not None
            and await has_listeners(
                self.client.bot, self.guild_id, self.channel_id, self.inactivity_settings
            )
        ):
            self._cancel_inactivity()
        elif self._inactivity_task is None and self.voice is not None:
            self._inactivity_task = asyncio.create_task(self._leave_after(timeout))

    async def _leave_after(self, timeout: float) -> None:
        await asyncio.sleep(timeout)
        if self.voice is None:
            return
        _log.info("Leaving the voice channel of %d due to inactivity", self.guild_id)
        # Leaving cleans up the player, which must not cancel this task.
        self._leave_task, self._inactivity_task = self._inactivity_task, None
        try:
            await self.voice.leave()
        except Exception:
            _log.exception("Could not leave the voice channel of %d", self.guild_id)

    def _cancel_inactivity(self) -> None:
        if self._inactivity_task is not None:
            self._inactivity_task.cancel()
            self._inactivity_task = None

    def cleanup(self) -> None:
        """Forget everything. This is called when the player is destroyed."""
        self._cancel_inactivity()
        self.client._dispatch_event(PlayerClosedEvent(self.guild_id, self.panel))
        self.panel = None
        self.voice = None
        self.channel_id = None
        self._voice_state = {}
        self.queue.reset()
