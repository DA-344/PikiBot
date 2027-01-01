"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# The connection with the dashboard. The bot writes what each player is doing in ``music_live``, and
# does what the dashboard asks for in ``music_action``.
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from collections.abc import Callable
from datetime import timedelta
from time import monotonic
from typing import TYPE_CHECKING, Any

import lavalink
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert

from PikiBot.API import Database, DatabaseEvent

from ..wrapper import (
    AutoPlayMode,
    LavalinkClient,
    Player,
    PlayerClosedEvent,
    PlayerRestoredEvent,
    QueueMode,
    ShuffleMode,
)
from ..wrapper.player import resolve
from .errors import Problem, explain
from .models import MusicAction, MusicLive
from .panels import Panels
from .polls import Polls
from .service import Music

if TYPE_CHECKING:
    from PikiBot.API import Bot

_log = logging.getLogger(__name__)
_LIVE: Any = MusicLive
_ACTION: Any = MusicAction

TOPIC = "music_queue"
# Several things can change at once, such as when a song ends and another one starts.
DELAY = 0.3
# The dashboard does not show a player that was not seen in some of these.
SEEN_INTERVAL = 60
# Later, whoever asked for it does not expect it anymore.
MAX_AGE = timedelta(seconds=20)
# The songs of the queue that the dashboard shows.
SHOWN = 100
# The results of a search.
FOUND = 20
# The dashboard moves the bar by itself, so only the jumps have to be told.
TOLERANCE = 2500


def _clean(text: str | None, length: int = 200) -> str:
    """PostgreSQL does not allow some characters in JSON."""
    return (text or "").replace("\0", "").encode(errors="replace").decode()[:length]


def _describe_song(track: lavalink.AudioTrack) -> dict[str, Any]:
    return {
        "id": _clean(track.identifier),
        "title": _clean(" ".join(track.title.split())),
        "author": _clean(track.author, 100),
        "length": None if track.is_stream else track.duration,
        "url": _clean(track.uri, 500) or None,
        "artwork": _clean(track.artwork_url, 500) or None,
        "source": _clean(track.source_name, 40),
    }


class Remote:
    """Shows the players in the dashboard, and controls them from there."""

    def __init__(
        self, bot: Bot, client: LavalinkClient, music: Music, panels: Panels, polls: Polls
    ) -> None:
        self.bot = bot
        self.client = client
        self.music = music
        self.panels = panels
        self.polls = polls
        # What each row has: the data, the position, and when it was written.
        self._written: dict[int, tuple[dict[str, Any], int, float]] = {}
        self._dirty: set[int] = set()
        self._wake = asyncio.Event()
        self._locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._writing: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._tasks: list[asyncio.Task[None]] = []
        self._searches: set[asyncio.Task[None]] = set()
        self._unsubscribe: Callable[[], None] | None = None
        self._ready = False

    def start(self) -> None:
        if not self.bot.use_db:
            return
        self.panels.on_refresh = self.publish
        for event in (lavalink.TrackStartEvent, lavalink.QueueEndEvent, PlayerRestoredEvent):
            self.client.add_event_hook(self._on_player, event=event)
        self.client.add_event_hook(self._on_close, event=PlayerClosedEvent)
        self._tasks = [
            asyncio.create_task(self._run(), name="music-remote"),
            asyncio.create_task(self._keep_seen(), name="music-remote-seen"),
        ]

    async def stop(self) -> None:
        """Stop, and tell the dashboard that nothing is playing."""
        self.panels.on_refresh = None
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        tasks = [*self._tasks, *self._searches]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks = []
        if self._ready and Database.is_initialized():
            self._ready = False
            try:
                async with asyncio.timeout(3), Database.acquire() as session:
                    await session.execute(delete(_LIVE))
            except Exception:
                _log.exception("Could not delete the players of the dashboard")

    # ---- what is playing --------------------------------------------------------------------

    def publish(self, guild_id: int) -> None:
        """Write soon what a player is doing."""
        self._dirty.add(guild_id)
        self._wake.set()

    async def _on_player(self, event: Any) -> None:
        self.publish(event.player.guild_id)

    async def _on_close(self, event: PlayerClosedEvent) -> None:
        self.publish(event.guild_id)

    async def _run(self) -> None:
        # The database connects after loading the modules.
        while not self._ready:
            await asyncio.sleep(0.5)
            if Database.is_initialized():
                await self._prepare()
        while True:
            await self._wake.wait()
            await asyncio.sleep(DELAY)
            self._wake.clear()
            while self._dirty:
                guild_id = self._dirty.pop()
                try:
                    await self.write(guild_id)
                except Exception:
                    # It is written again with the next change, or when it is seen.
                    self._written.pop(guild_id, None)
                    _log.exception("Could not show the player of %d in the dashboard", guild_id)

    async def _prepare(self) -> None:
        """Forget what another process left."""
        try:
            async with Database.acquire() as session:
                await session.execute(delete(_LIVE))
                await session.execute(delete(_ACTION))
        except Exception as error:
            _log.warning("The dashboard cannot control the music yet (%s)", type(error).__name__)
            await asyncio.sleep(SEEN_INTERVAL)
            return
        self._ready = True
        self._unsubscribe = Database.events.subscribe(TOPIC, self._on_action)
        for player in list(self.client.players.values()):
            self.publish(player.guild_id)

    async def _keep_seen(self) -> None:
        while True:
            await asyncio.sleep(SEEN_INTERVAL)
            if not self._ready:
                continue
            guild_ids = [player.guild_id for player in self.client.players.values()]
            try:
                async with Database.acquire() as session:
                    await session.execute(
                        update(_LIVE).where(_LIVE.guild_id.in_(guild_ids)).values(seen_at=func.now())
                    )
                    await session.execute(
                        delete(_ACTION).where(_ACTION.created_at < func.now() - MAX_AGE * 3)
                    )
            except Exception:
                _log.exception("Could not update the players of the dashboard")
            for guild_id in {*guild_ids, *self._written}:
                self.publish(guild_id)

    async def _name(self, guild_id: int, user_id: int) -> str:
        member: Any = await resolve(self.bot.cache.member(guild_id, user_id))
        return _clean(member.display_name, 100) if member is not None else ""

    async def _describe(self, player: Player) -> dict[str, Any]:
        queue, current = player.queue, player.current
        names: dict[int, str] = {}

        async def song(track: lavalink.AudioTrack) -> dict[str, Any]:
            user = track.requester
            if user and user not in names:
                names[user] = await self._name(player.guild_id, user)
            return {
                **_describe_song(track),
                "requester": names.get(user, ""),
                "autoplay": bool(track.extra.get("autoplay")),
            }

        total = queue.total_duration(with_autoplay=False)
        channel: Any = await resolve(self.bot.cache.channel(player.channel_id))
        return {
            "channel": _clean(getattr(channel, "name", None), 100),
            "listeners": len(await self.polls.listeners(player)),
            "paused": player.paused,
            "volume": player.volume,
            "loop": queue.mode.value,
            "shuffle": queue.shuffle_mode is ShuffleMode.PERSISTENT,
            "autoplay": player.autoplay_settings.mode is not AutoPlayMode.DISABLED,
            "previous": bool(queue.history),
            "track": await song(current) if current is not None else None,
            "queue": [await song(track) for track in queue[:SHOWN]],
            "total": len(queue),
            "duration": None if total == float("inf") else int(total),
        }

    async def write(self, guild_id: int) -> None:
        """Write what a player is doing now, if something changed."""
        if not self._ready:
            return
        async with self._writing[guild_id]:
            player = self.client.player_manager.get(guild_id)
            before = self._written.get(guild_id)
            if player is None:
                if before is not None:
                    async with Database.acquire() as session:
                        await session.execute(delete(_LIVE).where(_LIVE.guild_id == guild_id))
                    self._written.pop(guild_id, None)
                return
            data = await self._describe(player)
            position, now = player.position, monotonic()
            if before is not None and before[0] == data:
                moved = 0 if data["paused"] or data["track"] is None else int((now - before[2]) * 1000)
                if abs(before[1] + moved - position) < TOLERANCE:
                    return
            row = {"data": data, "position": position, "updated_at": func.now(), "seen_at": func.now()}
            async with Database.acquire() as session:
                await session.execute(
                    insert(_LIVE)
                    .values(guild_id=guild_id, **row)
                    .on_conflict_do_update(index_elements=["guild_id"], set_=row)
                )
            self._written[guild_id] = data, position, now

    # ---- what the dashboard asks for --------------------------------------------------------

    async def _on_action(self, event: DatabaseEvent) -> None:
        """Do what is pending. Each server has its own order, and does not wait for the others."""
        query = select(_ACTION.guild_id).where(_ACTION.status == "pending").distinct()
        if event.guild_id is not None:
            query = query.where(_ACTION.guild_id == event.guild_id)
        async with Database.acquire() as session:
            guild_ids = list(await session.scalars(query))
        await asyncio.gather(*(self._work(guild_id) for guild_id in guild_ids))

    async def _work(self, guild_id: int) -> None:
        async with self._locks[guild_id]:
            while (action := await self._next(guild_id)) is not None:
                if action[2] == "search":
                    # It does not change anything, so the others do not have to wait for it.
                    task = asyncio.create_task(self._do(guild_id, *action), name="music-search")
                    self._searches.add(task)
                    task.add_done_callback(self._searches.discard)
                else:
                    await self._do(guild_id, *action)

    async def _do(
        self, guild_id: int, action_id: int, actor_id: int, kind: str, data: dict[str, Any], is_old: bool
    ) -> None:
        error = result = None
        # The dashboard knows the errors by their English text, and translates them for each person.
        with self.bot.use_locale(None):
            try:
                if is_old:
                    raise Problem("PikiBot did not answer in time.")
                if not await self.bot.switches.is_enabled(guild_id, __name__):
                    raise Problem("Music is turned off in this server.")
                if kind == "search":
                    tracks = await self.music.find(str(data["query"]), FOUND)
                    result = [_describe_song(track) for track in tracks]
                else:
                    await self.perform(guild_id, actor_id, kind, data)
                    # Whoever asked for it sees the result as soon as they know it is done.
                    await self.write(guild_id)
            except (KeyError, TypeError, ValueError, IndexError):
                _log.warning("Invalid music action (%s)", kind, exc_info=True)
                error = "That cannot be done."
            except Exception as problem:
                error = explain(problem)
                if error is None:
                    _log.exception("Could not do what the dashboard asked for (%s)", kind)
                    error = "Something went wrong."
        await self._finish(action_id, error, result)

    @staticmethod
    async def _next(guild_id: int) -> tuple[int, int, str, dict[str, Any], bool] | None:
        """Take the oldest action. It is never done twice, even if the bot stops."""
        async with Database.acquire() as session:
            row = (
                await session.execute(
                    select(_ACTION, (_ACTION.created_at < func.now() - MAX_AGE).label("is_old"))
                    .where(_ACTION.guild_id == guild_id, _ACTION.status == "pending")
                    .order_by(_ACTION.id)
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
            ).first()
            if row is None:
                return None
            action = row[0]
            action.status = "running"
            return action.id, action.actor_id, action.kind, action.data, row.is_old

    @staticmethod
    async def _finish(action_id: int, error: str | None, result: Any = None) -> None:
        async with Database.acquire() as session:
            if result is not None:
                await session.execute(
                    update(_ACTION)
                    .where(_ACTION.id == action_id)
                    .values(status="done", result=result, data={})
                )
            elif error is None:
                await session.execute(delete(_ACTION).where(_ACTION.id == action_id))
            else:
                await session.execute(
                    update(_ACTION)
                    .where(_ACTION.id == action_id)
                    .values(status="failed", error=error[:300], data={})
                )

    async def perform(self, guild_id: int, actor_id: int, kind: str, data: dict[str, Any]) -> None:
        """Do something. The dashboard only lets the DJs in, so nothing needs votes.

        They do not have to be listening, except to bring the bot to their channel.
        """
        music = self.music
        if kind == "add":
            await music.add(guild_id, actor_id, str(data["query"]))
            self.panels.refresh(music.get(guild_id))
            return
        player = music.get(guild_id)
        queue = player.queue

        def index() -> int:
            # The queue could have changed since it was shown.
            return music.find_index(player, int(data["position"]), str(data["song"]))

        match kind:
            case "pause":
                await music.pause(player, bool(data["value"]))
            case "skip" | "previous":
                current = player.current
                if current is not None and current.identifier != data["song"]:
                    raise Problem("The song has already changed.")
                await (music.skip(player) if kind == "skip" else music.previous(player))
            case "volume":
                await music.set_volume(player, int(data["value"]))
            case "shuffle":
                music.toggle_shuffle(player, bool(data["value"]))
            case "loop":
                music.set_loop(player, QueueMode(data["value"]))
            case "autoplay":
                music.toggle_autoplay(player, bool(data["value"]))
            case "jump":
                await music.jump(player, index())
            case "remove":
                queue.remove_at(index())
            case "move":
                queue.move(index(), min(max(int(data["to"]), 1), len(queue)) - 1)
            case "clear":
                queue.clear()
            case "stop":
                await music.stop(player)
                return
            case _:
                raise ValueError(kind)
        self.panels.refresh(player)
