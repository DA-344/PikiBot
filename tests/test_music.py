"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

# Lavalink.py connects to small servers that answer like Lavalink, so nothing of it is replaced.
from __future__ import annotations

import asyncio
import os
import re
import signal
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import wraps
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import lavalink
import pytest
import rcrd
from aiohttp import web
from sqlalchemy import delete, event, insert, select, update

from PikiBot.API import Database, PikiBot, Translator
from PikiBot.Core.database import create_engine
from PikiBot.Core.i18n import answering
from PikiBot.Modules.Music import main
from PikiBot.Modules.Music.bundles.base import error_text
from PikiBot.Modules.Music.bundles.panel import PanelBundle
from PikiBot.Modules.Music.bundles.playback import PlaybackBundle
from PikiBot.Modules.Music.bundles.queue import QueueBundle
from PikiBot.Modules.Music.bundles.settings import SettingsBundle
from PikiBot.Modules.Music.core import (
    icons,
    messages as messages_module,
    panels as panels_module,
    polls as polls_module,
    views,
)
from PikiBot.Modules.Music.core.errors import Problem
from PikiBot.Modules.Music.core.models import (
    MusicAction,
    MusicGuild,
    MusicLive,
    MusicPlayerSnapshot,
)
from PikiBot.Modules.Music.core.options import (
    Artwork,
    GuildOptions,
    PanelOptions,
    is_rule,
    load_panel,
    votes_needed,
)
from PikiBot.Modules.Music.core.panels import Panels
from PikiBot.Modules.Music.core.polls import Polls
from PikiBot.Modules.Music.core.remote import Remote
from PikiBot.Modules.Music.core.service import Music
from PikiBot.Modules.Music.core.sessions import MAX_AGE, PlayerSessions
from PikiBot.Modules.Music.core.store import Settings
from PikiBot.Modules.Music.wrapper import (
    AutoPlayMode,
    CacheSettings,
    HistorySettings,
    InactivityMode,
    LavalinkClient,
    NoAvailableNode,
    NotConnected,
    Player,
    PlayerSnapshot,
    Queue,
    QueueEmpty,
    QueueMode,
    ShuffleMode,
    TrackSkippedEvent,
    VoiceClient,
    set_client,
)
from PikiBot.Modules.Music.wrapper.cache import SLRUCache

GUILD, CHANNEL, ME, USER = 100, 200, 1, 10
LOCALES = Path(main.__file__).parent / "locales"
MODEL: Any = MusicPlayerSnapshot
GUILD_MODEL: Any = MusicGuild


def raw(name: str, **info: Any) -> dict[str, Any]:
    return {
        "encoded": f"encoded-{name}",
        "info": {
            "identifier": name,
            "isSeekable": True,
            "author": "someone",
            "length": 100_000,
            "isStream": False,
            "position": 0,
            "title": name,
            "uri": None,
            "sourceName": "youtube",
            **info,
        },
        "pluginInfo": {},
        "userData": {},
    }


def track(name: str, **info: Any) -> lavalink.AudioTrack:
    return lavalink.AudioTrack(raw(name, **info))


def names(tracks: Any) -> list[str]:
    return [item.identifier for item in tracks]


async def until(check: Callable[[], Any]) -> None:
    # Lavalink.py waits some seconds to connect again.
    async with asyncio.timeout(20):
        while not check():
            await asyncio.sleep(0.01)


class Node:
    """A Lavalink server."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.players: dict[str, dict[str, Any]] = {}
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.searches: list[str] = []
        self.results: dict[str, Any] = {}
        self.fails = False
        self.gate: asyncio.Event | None = None
        self.sockets: list[web.WebSocketResponse] = []
        self.sessions = 0
        self.port = 0

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/v4/websocket", self.websocket)
        app.router.add_get("/v4/loadtracks", self.load)
        app.router.add_route("*", "/v4/sessions/{session}/players/{guild}", self.player)
        self.runner = web.AppRunner(app, shutdown_timeout=0.1)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", self.port)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]  # ty: ignore

    async def stop(self) -> None:
        for socket in self.sockets:
            await socket.close()
        self.sockets.clear()
        self.players.clear()
        await self.runner.cleanup()

    async def websocket(self, request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        self.sessions += 1
        self.sockets.append(socket)
        await socket.send_json(
            {"op": "ready", "sessionId": f"s{self.sessions}", "resumed": False}
        )
        async for _ in socket:
            pass
        return socket

    async def load(self, request: web.Request) -> web.Response:
        query = request.query["identifier"]
        self.searches.append(query)
        empty = {"loadType": "empty", "data": {}}
        return web.json_response(self.results.get(query, empty))

    async def player(self, request: web.Request) -> web.Response:
        guild = request.match_info["guild"]
        if request.match_info["session"] != f"s{self.sessions}":
            return web.json_response({}, status=404)
        if request.method == "DELETE":
            self.requests.append(("DELETE", {}))
            self.players.pop(guild, None)
            await self.event("TrackEndEvent", reason="finished")
            return web.Response(status=204)
        data = await request.json()
        self.requests.append(("PATCH", data))
        if self.gate is not None:
            await self.gate.wait()
        if self.fails:
            return web.json_response(
                {
                    "timestamp": 0,
                    "status": 500,
                    "error": "no",
                    "message": "no",
                    "path": "/",
                },
                status=500,
            )
        self.players.setdefault(guild, {}).update(data)
        if data.get("track", {}).get("encoded"):
            await self.event("TrackStartEvent")
        return web.json_response({"paused": False, "volume": 100})

    async def event(self, kind: str, **data: Any) -> None:
        await self.send(op="event", type=kind, **data)

    async def send(self, **data: Any) -> None:
        for socket in self.sockets:
            await socket.send_json({"guildId": str(GUILD), **data})

    @property
    def playing(self) -> str | None:
        return self.players.get(str(GUILD), {}).get("track", {}).get("encoded")


class World:
    client: LavalinkClient

    def __init__(self) -> None:
        self.nodes = [Node("a"), Node("b")]
        self.states: list[Any] = [
            listener(user, bot=bot) for user, bot in ((ME, True), (USER, False))
        ]
        cache = SimpleNamespace(
            voice_states=lambda _: self.states, member=lambda *_: None
        )
        self.bot: Any = SimpleNamespace(user=SimpleNamespace(id=ME), cache=cache)
        self.locale = "en"
        self.translator: Any = None

        async def resolve(_: int) -> str:
            return self.locale

        self.bot.languages = SimpleNamespace(resolve=resolve)
        self.bot.use_locale = lambda locale: answering(self.bot, locale)
        self.bot.translator_for = lambda _: self.translator
        self.left = 0

    async def join(self) -> VoiceClient:
        channel: Any = SimpleNamespace(guild_id=GUILD, id=CHANNEL)
        voice = VoiceClient(channel)

        async def leave() -> None:
            self.left += 1
            await voice.disconnect()

        voice.leave = leave
        await voice.connect(info())
        return voice

    def of(self, player: Player) -> Node:
        return next(node for node in self.nodes if node.name == player.node.name)

    def other(self, player: Player) -> tuple[Node, lavalink.Node]:
        node = next(node for node in self.client.nodes if node is not player.node)
        return next(n for n in self.nodes if n.name == node.name), node


def listener(user: int, channel: int = CHANNEL, *, bot: bool = False) -> Any:
    return SimpleNamespace(
        user_id=user,
        channel_id=channel,
        member=member(bot),
        deaf=False,
        self_deaf=False,
    )


def member(bot: bool) -> Any:
    return SimpleNamespace(user=SimpleNamespace(bot=bot))


def info(**changes: Any) -> Any:
    return SimpleNamespace(
        **{
            "guild_id": GUILD,
            "channel_id": CHANNEL,
            "user_id": ME,
            "session_id": "session",
            "token": "token",
            "endpoint": "somewhere.discord.media",
            **changes,
        }
    )


@asynccontextmanager
async def world() -> AsyncGenerator[World]:
    it = World()
    for node in it.nodes:
        await node.start()
    it.client = LavalinkClient(it.bot)
    for node in it.nodes:
        it.client.add_node("127.0.0.1", node.port, "pw", "us", node.name)
    set_client(it.client)
    try:
        await until(lambda: len(it.client.get_ready_nodes()) == 2)
        yield it
    finally:
        set_client(None)
        await it.client.close()
        for node in it.nodes:
            await node.stop()


def in_world(test: Callable[[World], Awaitable[None]]) -> Callable[[], None]:
    async def run() -> None:
        async with world() as it:
            await test(it)

    @wraps(test)
    def wrapper() -> None:
        asyncio.run(run())

    del wrapper.__wrapped__
    return wrapper


# ---- cache and queue ---------------------------------------------------------------------------


def test_popular_searches_survive_many_new_ones():
    cache: SLRUCache[str, int] = SLRUCache(CacheSettings(max_items=5))
    cache.put("popular", 1)
    assert cache.get("popular") == 1
    for number in range(20):
        cache.put(f"once-{number}", number)
    assert len(cache) == 5
    assert cache.get("popular") == 1
    assert cache.get("once-0") is None


@pytest.mark.parametrize("size", [0, 1, 2])
def test_small_caches_keep_their_size(size: int):
    cache: SLRUCache[int, int] = SLRUCache(CacheSettings(max_items=size))
    for number in range(5):
        cache.put(number, number)
        cache.get(number)
    assert len(cache) == size


def test_queue_keeps_the_history():
    queue = Queue()
    queue.put([track("a"), track("b")])
    assert queue.get().identifier == "a"
    assert queue.get().identifier == "b"
    assert names(queue.history) == ["a"]
    assert queue.previous().identifier == "a"
    assert names(queue) == ["b"]


@pytest.mark.parametrize("history", [True, False])
def test_loop_all_starts_over(history: bool):
    queue = Queue(
        mode=QueueMode.LOOP_ALL, history_settings=HistorySettings(enabled=history)
    )
    queue.put([track(name) for name in "abc"])
    assert "".join(queue.get().identifier for _ in range(7)) == "abcabca"


def test_added_tracks_are_played_before_autoplay():
    queue = Queue()
    queue.put_autoplay([track("auto")])
    queue.put(track("mine"))
    assert names([queue.get(), queue.get()]) == ["mine", "auto"]
    with pytest.raises(QueueEmpty):
        queue.get()


def test_persistent_shuffle_does_not_change_the_order():
    queue = Queue()
    queue.put([track(str(number)) for number in range(50)])
    queue.shuffle_mode = ShuffleMode.PERSISTENT
    taken = names(queue.get() for _ in range(10))
    assert taken != [str(number) for number in range(10)]
    left = [int(name) for name in names(queue)]
    assert left == sorted(left)


def test_key_avoids_the_current_artist():
    queue = Queue()
    queue.put([track("a", author="x"), track("b", author="x"), track("c", author="y")])
    queue.get()
    assert queue.get(key=lambda item: item.author).identifier == "c"


# ---- playback ----------------------------------------------------------------------------------


@in_world
async def test_tracks_follow_each_other(it: World):
    player = (await it.join()).player
    player.queue.put([track("b"), track("c")])
    await player.play(track("a"))
    node = it.of(player)
    await heard(it, player, 99_000)
    await node.event("TrackEndEvent", reason="finished")
    await until(lambda: node.playing == "encoded-b")
    await player.skip()
    assert node.playing == "encoded-c"
    assert names(player.queue.history) == ["a", "b"]
    assert await player.skip() is None
    assert player.current is None
    assert (await player.previous()).identifier == "c"


@in_world
async def test_a_broken_track_is_not_repeated(it: World):
    player = (await it.join()).player
    player.queue.mode = QueueMode.LOOP
    await player.play(track("broken"))
    player.queue.put(track("b"))
    skipped: list[str] = []

    async def on_skip(event: TrackSkippedEvent) -> None:
        skipped.append(event.track.identifier)

    it.client.add_event_hook(on_skip, event=TrackSkippedEvent)
    first = it.of(player)
    await first.event("TrackEndEvent", reason="loadFailed")
    # The other node could have been able to play it.
    await until(lambda: it.of(player) is not first)
    assert it.of(player).playing == "encoded-broken" and not skipped
    await it.of(player).event("TrackEndEvent", reason="loadFailed")
    await until(lambda: it.of(player).playing == "encoded-b")
    await until(lambda: skipped == ["broken"])
    assert not player.queue.history


async def heard(it: World, player: Player, position: int) -> None:
    """The node says how much of the song was played."""
    await it.of(player).send(
        op="playerUpdate",
        state={"time": 0, "position": position, "connected": True, "ping": 1},
    )
    await until(lambda: position <= player._last_position < position + 1000)


@pytest.mark.parametrize("kind", ["finished", "loadFailed", "stuck"])
def test_a_cut_song_continues_in_another_node(kind: str):
    @in_world
    async def run(it: World) -> None:
        player = (await it.join()).player
        await player.play(track("a"))
        player.queue.put(track("b"))
        first = it.of(player)
        await heard(it, player, 40_000)
        # The node forgets the position when the song ends, but it was played.
        await first.send(
            op="playerUpdate",
            state={"time": 0, "position": 0, "connected": True, "ping": 1},
        )
        if kind == "stuck":
            await first.event("TrackStuckEvent", thresholdMs=10_000)
        else:
            await first.event("TrackEndEvent", reason=kind)
        await until(lambda: it.of(player) is not first)
        now = it.of(player)
        assert now.playing == "encoded-a"
        assert 40_000 <= now.players[str(GUILD)]["position"] < 42_000
        assert names([player.current]) == ["a"] and names(player.queue) == ["b"]
        # The node that cut it is the last option for the next songs.
        assert it.client.get_best_node().name == now.name

        await heard(it, player, 99_000)
        await now.event("TrackEndEvent", reason="finished")
        await until(lambda: it.of(player).playing == "encoded-b")
        assert names(player.queue.history) == ["a"]

    run()


@in_world
async def test_a_song_that_is_shorter_than_it_says_ends(it: World):
    player = (await it.join()).player
    await player.play(track("a"))
    player.queue.put(track("b"))
    await heard(it, player, 88_000)
    first = it.of(player)
    await first.event("TrackEndEvent", reason="finished")
    await until(lambda: it.of(player) is not first)
    await it.of(player).event("TrackEndEvent", reason="finished")
    await until(lambda: it.of(player).playing == "encoded-b")


@in_world
async def test_a_cut_song_with_only_one_node(it: World):
    player = (await it.join()).player
    await it.other(player)[0].stop()
    await until(lambda: len(it.client.get_ready_nodes()) == 1)
    await player.play(track("a"))
    player.queue.put(track("b"))
    await heard(it, player, 40_000)
    node = it.of(player)
    count = len(node.requests)
    await node.event("TrackEndEvent", reason="loadFailed")
    await until(lambda: len(node.requests) > count)
    assert node.playing == "encoded-a"
    await node.event("TrackEndEvent", reason="loadFailed")
    await until(lambda: node.playing == "encoded-b")


@in_world
async def test_a_late_failure_does_not_skip_the_new_song(it: World):
    player = (await it.join()).player
    await player.play(track("a"))
    player.queue.put([track("b"), track("c")])
    node = it.of(player)
    async with player._advance_lock:
        await node.event("TrackEndEvent", reason="loadFailed")
        await asyncio.sleep(0.1)
        await player._advance()
    await asyncio.sleep(0.1)
    assert names([player.current]) == ["b"] and it.of(player) is node


@in_world
async def test_searches_try_other_nodes(it: World):
    best = next(
        node for node in it.nodes if node.name == it.client.get_best_node().name
    )
    other = next(node for node in it.nodes if node is not best)
    failure = {
        "message": "no",
        "severity": "common",
        "cause": "x",
        "causeStackTrace": "",
    }
    best.results["https://x/a"] = {"loadType": "error", "data": failure}
    other.results["https://x/a"] = {"loadType": "track", "data": raw("a")}
    assert names((await it.client.search("https://x/a")).tracks) == ["a"]


@in_world
async def test_autoplay_finds_related_tracks(it: World):
    player = (await it.join()).player
    player.autoplay_settings.mode = AutoPlayMode.ENABLED
    player.autoplay_settings.discovery_count = 2
    query = "https://www.youtube.com/watch?v=a&list=RDa"
    result = {
        "loadType": "playlist",
        "data": {
            "info": {"name": "Mix"},
            "pluginInfo": {},
            "tracks": [raw(name) for name in "abcd"],
        },
    }
    for node in it.nodes:
        node.results[query] = result
    await player.play(track("a"))
    found = await player.skip()
    assert found is not None
    assert found.identifier == "b"
    assert found.extra["autoplay"] is True
    assert names(player.queue.autoplay_tracks) == ["c"]


@in_world
async def test_cached_results_are_not_shared(it: World):
    for node in it.nodes:
        node.results["ytsearch:x"] = {"loadType": "search", "data": [raw("x")]}
    first = await it.client.search("x")
    first.tracks[0].requester = USER
    second = await it.client.search("x")
    assert second.tracks[0].requester == 0
    assert sum(len(node.searches) for node in it.nodes) == 1
    # What was not found may exist later.
    await it.client.search("y")
    await it.client.search("y")
    assert sum(len(node.searches) for node in it.nodes) == 3


@in_world
async def test_position_is_kept_until_voice_connects(it: World):
    player = (await it.join()).player
    await player.play(track("a"), start=20_000)

    async def update(connected: bool, position: int) -> None:
        state = {"time": 0, "position": position, "connected": connected, "ping": 0}
        for socket in it.of(player).sockets:
            await socket.send_json(
                {"op": "playerUpdate", "guildId": str(GUILD), "state": state}
            )

    await update(False, 0)
    await asyncio.sleep(0.05)
    assert player.position >= 20_000
    await update(True, 50_000)
    await until(lambda: player.position >= 50_000)


# ---- nodes -------------------------------------------------------------------------------------


@in_world
async def test_moving_to_another_node(it: World):
    player = (await it.join()).player
    old, (new, target) = it.of(player), it.other(player)
    player.queue.put(track("b"))
    await player.set_volume(50)
    await player.set_filters(lavalink.Timescale(speed=1.5))
    await player.play(track("a"), start=30_000, end=90_000)
    await player.move_to(target)
    # The old node says that the track finished when its player is destroyed.
    await asyncio.sleep(0.1)

    state = new.players[str(GUILD)]
    assert state["track"]["encoded"] == "encoded-a"
    assert 30_000 <= state["position"] < 31_000
    assert state["endTime"] == 90_000
    assert state["volume"] == 50
    assert state["filters"]["timescale"]["speed"] == 1.5
    assert state["voice"] == {
        "token": "token",
        "endpoint": "somewhere.discord.media",
        "sessionId": "session",
        "channelId": str(CHANNEL),
    }
    assert not old.players
    assert player.node is target
    assert player.current is not None
    assert player.current.identifier == "a"
    assert names(player.queue) == ["b"]


@in_world
async def test_a_failed_move_goes_back(it: World):
    player = (await it.join()).player
    old, (new, target) = it.of(player), it.other(player)
    await player.play(track("a"), start=5_000)
    new.fails = True
    with pytest.raises(lavalink.RequestError):
        await player.move_to(target)
    assert it.of(player) is old
    assert old.playing == "encoded-a"
    await player.pause()
    assert old.requests[-1] == ("PATCH", {"paused": True})


@in_world
async def test_commands_wait_for_the_move(it: World):
    player = (await it.join()).player
    new, target = it.other(player)
    await player.play(track("a"))
    new.gate = asyncio.Event()
    move = asyncio.create_task(player.move_to(target))
    await until(lambda: new.requests)
    volume = asyncio.create_task(player.set_volume(10))
    await asyncio.sleep(0.05)
    assert not volume.done()
    new.gate.set()
    await asyncio.gather(move, volume)
    assert new.players[str(GUILD)]["volume"] == 10


@in_world
async def test_leaving_during_a_move_leaves_nothing_behind(it: World):
    voice = await it.join()
    player = voice.player
    new, target = it.other(player)
    await player.play(track("a"))
    new.gate = asyncio.Event()
    move = asyncio.create_task(player.move_to(target))
    await until(lambda: new.requests)
    await voice.disconnect()
    new.gate.set()
    await move
    assert not any(node.players for node in it.nodes)


@in_world
async def test_a_dead_node_is_replaced(it: World):
    player = (await it.join()).player
    old, (new, _) = it.of(player), it.other(player)
    await player.play(track("a"), start=20_000)
    await old.stop()
    await until(lambda: new.playing == "encoded-a" and not player._interrupted)
    assert it.of(player) is new
    assert 20_000 <= new.players[str(GUILD)]["position"] < 22_000


@in_world
async def test_music_returns_when_a_node_does(it: World):
    player = (await it.join()).player
    old, (new, _) = it.of(player), it.other(player)
    await player.play(track("a"), start=20_000)
    # The other one is connected, but does not work.
    new.fails = True
    await old.stop()
    await until(lambda: any(kind == "PATCH" for kind, _ in new.requests))
    await until(lambda: not player._lock.locked())
    position = player.position
    await asyncio.sleep(0.05)
    assert player.position == position
    await old.start()
    await until(lambda: old.playing == "encoded-a")
    assert old.players[str(GUILD)]["position"] == position


@in_world
async def test_no_nodes(it: World):
    for node in it.nodes:
        await node.stop()
    await until(lambda: not it.client.get_ready_nodes())
    with pytest.raises(NoAvailableNode):
        await it.join()
    assert not it.client.players


# ---- voice -------------------------------------------------------------------------------------


@in_world
async def test_the_channel_is_updated(it: World):
    voice = await it.join()
    await voice.update(info(channel_id=201))
    sent = it.of(voice.player).players[str(GUILD)]["voice"]
    assert sent["channelId"] == "201"
    assert voice.player.channel_id == 201


@in_world
async def test_a_failed_connection_leaves_no_player(it: World):
    for node in it.nodes:
        node.fails = True
    with pytest.raises(lavalink.RequestError):
        await it.join()
    assert not it.client.players


@in_world
async def test_disconnecting_destroys_the_player(it: World):
    voice = await it.join()
    node = it.of(voice.player)
    await voice.disconnect()
    assert not node.players
    with pytest.raises(NotConnected):
        _ = voice.player
    await voice.disconnect()


@in_world
async def test_leaves_when_nobody_listens(it: World):
    player = (await it.join()).player
    player.inactivity_settings.timeout = 0.05
    await player.play(track("a"))
    await asyncio.sleep(0.1)
    assert it.left == 0

    listener = it.states.pop()
    await player.check_inactivity()
    it.states.append(listener)
    await player.check_inactivity()
    await asyncio.sleep(0.1)
    assert it.left == 0

    it.states[-1].member = member(bot=True)
    player.inactivity_settings.mode = InactivityMode.ONLY_SELF
    await player.check_inactivity()
    assert player._inactivity_task is None
    player.inactivity_settings.mode = InactivityMode.ALL_BOTS
    await player.check_inactivity()
    await until(lambda: it.left == 1)
    await until(lambda: not it.client.players)


# ---- the module --------------------------------------------------------------------------------


def test_environment(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LAVALINK_NODE_COUNT", "")
    monkeypatch.setenv("LAVALINK_NODE_1_SERVER_HOST", "localhost")
    monkeypatch.setenv("LAVALINK_NODE_1_SERVER_PORT", "2333")
    monkeypatch.setenv("LAVALINK_NODE_1_SERVER_PASSWORD", "pw")
    monkeypatch.setenv("LAVALINK_NODE_1_SERVER_REGION", "")
    (node,) = main.get_env_vars()
    assert (node["port"], node["region"], node["ssl"]) == (2333, "us", False)


# ---- snapshots ---------------------------------------------------------------------------------


async def fill(player: Player) -> None:
    """Give a player a state where nothing has its default value."""
    first = track("a")
    first.extra.update(requester=USER, autoplay=True, message=object())
    player.queue.put([track("b", title="\0 ñ 🎵"), track("c")])
    player.queue.put_autoplay([track("d")])
    await player.play(track("old"))
    await player.play(first, start=30_000, end=90_000, volume=50)
    await player.set_filters(lavalink.Timescale(speed=1.5), lavalink.Volume(0.5))
    await player.pause()
    player.queue.mode = QueueMode.LOOP_ALL
    player.queue.shuffle_mode = ShuffleMode.PERSISTENT
    player.autoplay_settings.mode = AutoPlayMode.ENABLED
    player.inactivity_settings.user_ids = {USER}
    player._seeds = {"seed"}


def check_filled(player: Player) -> None:
    current = player.current
    assert current is not None
    assert current.identifier == "a"
    assert current.requester == USER
    assert current.extra["autoplay"] is True
    assert "message" not in current.extra
    assert 30_000 <= player.position < 60_000
    assert (player.volume, player.paused, player._end_time) == (50, True, 90_000)
    assert player.filters[lavalink.Timescale].values["speed"] == 1.5
    assert player.filters[lavalink.Volume].values == 0.5
    queue = player.queue
    assert names(queue) == ["b", "c"]
    assert queue[0].title == "\0 ñ 🎵"
    assert names(queue._autoplay_items) == ["d"]
    assert names(queue.history) == ["old"]
    assert queue.mode is QueueMode.LOOP_ALL
    assert queue.shuffle_mode is ShuffleMode.PERSISTENT
    assert player.autoplay_settings.mode is AutoPlayMode.ENABLED
    assert player.inactivity_settings.user_ids == {USER}
    assert player._seeds == {"seed"}


@in_world
async def test_a_snapshot_recreates_the_player(it: World):
    voice = await it.join()
    await fill(voice.player)
    data = voice.player.create_snapshot().encode()
    assert b'"token"' not in data
    assert b"somewhere.discord.media" not in data
    await voice.leave()

    player = (await it.join()).player
    assert player.current is None
    await player.load_snapshot(PlayerSnapshot.decode(data))
    check_filled(player)
    sent = it.of(player).players[str(GUILD)]
    assert sent["track"]["encoded"] == "encoded-a"
    assert 30_000 <= sent["position"] < 60_000
    assert (sent["paused"], sent["volume"], sent["endTime"]) == (True, 50, 90_000)
    assert sent["filters"]["timescale"]["speed"] == 1.5
    assert sent["voice"]["token"] == "token"
    # It continues to work as usual.
    await player.skip()
    assert names(player.queue.history) == ["old", "a"]


@in_world
async def test_a_snapshot_is_a_copy(it: World):
    player = (await it.join()).player
    await fill(player)
    snapshot = player.create_snapshot()
    player.queue.clear()
    player.queue.history.clear()
    player.inactivity_settings.user_ids.clear()
    player.filters[lavalink.Timescale].values["speed"] = 9
    player._seeds.clear()
    await player.load_snapshot(snapshot)
    check_filled(player)


@in_world
async def test_a_failing_node_is_replaced(it: World):
    player = (await it.join()).player
    await player.play(track("a"), start=30_000)
    old, (new, _) = it.of(player), it.other(player)
    old.fails = True
    await player.set_volume(30)
    assert it.of(player) is new
    assert new.playing == "encoded-a"
    assert new.players[str(GUILD)]["position"] >= 30_000
    assert new.players[str(GUILD)]["volume"] == 30


@in_world
async def test_a_track_starts_in_another_node_if_one_fails(it: World):
    player = (await it.join()).player
    old, (new, _) = it.of(player), it.other(player)
    old.fails = True
    await player.play(track("a"))
    assert it.of(player) is new
    assert new.playing == "encoded-a"


@in_world
async def test_nothing_moves_if_every_node_fails(it: World):
    player = (await it.join()).player
    await player.play(track("a"))
    old = it.of(player)
    for node in it.nodes:
        node.fails = True
    with pytest.raises(lavalink.LavalinkError):
        await player.set_volume(30)
    assert it.of(player) is old
    assert player.volume == 100
    assert names([player.current]) == ["a"]


# ---- restarts ----------------------------------------------------------------------------------


def in_database(test: Callable[[World], Awaitable[None]]) -> Callable[[str], None]:
    name = getattr(test, "__name__", "test")

    def wrapper(database_url: str) -> None:
        @in_world
        async def run(it: World) -> None:
            await Database.connect(create_engine(database_url), create_tables=False)
            try:
                async with Database.acquire() as session:
                    await session.execute(delete(MODEL))
                it.bot.use_db = it.bot.is_ready = True
                it.bot.cache.voice_state = lambda *_: SimpleNamespace(
                    self_mute=False, self_deaf=True
                )
                await test(it)
            finally:
                await Database.close()

        run()

    wrapper.__name__ = name
    return wrapper


async def stored() -> list[int]:
    async with Database.acquire() as session:
        return list(await session.scalars(select(MODEL.guild_id)))


class Sessions(PlayerSessions):
    """Joins the channels of the test, as there is no gateway."""

    def __init__(self, it: World) -> None:
        super().__init__(it.bot, it.client)
        self.it = it
        self.options: dict[str, Any] = {}

    async def _find_channel(self, guild_id: int, channel_id: int) -> Any:
        assert (guild_id, channel_id) == (GUILD, CHANNEL)

        async def connect(**options: Any) -> VoiceClient:
            self.options = options
            return await self.it.join()

        return SimpleNamespace(id=channel_id, connect=connect)

    async def finish(self) -> None:
        self.start()
        assert self._task is not None
        await self._task


async def stop_bot(it: World) -> None:
    """Store a player with a state, as when the bot stops."""
    voice = await it.join()
    await fill(voice.player)
    await Sessions(it).stop()
    await voice.leave()
    assert it.client.player_manager.get(GUILD) is None


@in_database
async def test_players_continue_after_a_restart(it: World):
    await stop_bot(it)
    assert await stored() == [GUILD]
    sessions = Sessions(it)
    await sessions.finish()
    player = it.client.player_manager.get(GUILD)
    assert player is not None
    check_filled(player)
    assert it.of(player).playing == "encoded-a"
    assert (sessions.options["self_mute"], sessions.options["self_deaf"]) == (
        False,
        True,
    )
    # The row stays while there is music, in case the bot is killed.
    assert await stored() == [GUILD]
    await player.stop(clear_queue=True)
    await sessions.stop()
    assert await stored() == []


@in_database
async def test_finished_players_are_not_stored(it: World):
    await it.join()
    await Sessions(it).stop()
    assert await stored() == []


@in_database
async def test_players_wait_for_a_node(it: World):
    await stop_bot(it)
    ready = it.client.get_ready_nodes
    it.client.get_ready_nodes = list
    sessions = Sessions(it)
    sessions.start()
    await asyncio.sleep(0.7)
    # Stopping again before that keeps them for the next time.
    await sessions.stop()
    assert await stored() == [GUILD]
    it.client.get_ready_nodes = ready
    await Sessions(it).finish()
    assert it.client.player_manager.get(GUILD) is not None


@in_database
async def test_old_players_are_forgotten(it: World):
    await stop_bot(it)
    async with Database.acquire() as session:
        await session.execute(
            update(MODEL).values(updated_at=datetime.now(UTC) - MAX_AGE * 2)
        )
    await Sessions(it).finish()
    assert it.client.player_manager.get(GUILD) is None
    assert await stored() == []


@in_database
async def test_the_bot_does_not_join_an_empty_channel(it: World):
    await stop_bot(it)
    it.states.clear()
    await Sessions(it).finish()
    assert it.client.player_manager.get(GUILD) is None
    assert await stored() == []


@in_database
async def test_an_invalid_snapshot_is_deleted(it: World):
    async with Database.acquire() as session:
        await session.execute(
            insert(MODEL).values(guild_id=GUILD, data=b"{}", position=0)
        )
    await Sessions(it).finish()
    assert await stored() == []


@in_database
async def test_a_new_player_is_not_replaced(it: World):
    await stop_bot(it)
    player = (await it.join()).player
    await player.play(track("new"))
    sessions = Sessions(it)
    await sessions.finish()
    assert names([player.current]) == ["new"]
    await sessions.stop()
    async with Database.acquire() as session:
        data = await session.scalar(select(MODEL.data))
    assert names([PlayerSnapshot.decode(data).playback.track.to_track()]) == ["new"]  # ty: ignore


async def row() -> Any:
    async with Database.acquire() as session:
        return (
            await session.execute(select(MODEL.data, MODEL.position, MODEL.updated_at))
        ).one()


def watch() -> list[str]:
    """Collect what is written in the database."""
    written: list[str] = []

    def add(_: Any, __: Any, statement: str, *___: Any) -> None:
        if not statement.startswith("SELECT"):
            written.append(statement.split()[0])

    engine = Database.__engine__
    assert engine is not None
    event.listen(engine.sync_engine, "before_cursor_execute", add)
    return written


@in_database
async def test_only_the_position_is_written_if_nothing_else_changed(it: World):
    player = (await it.join()).player
    player.queue.put(track("b"))
    await player.play(track("a"), start=10_000)
    sessions = Sessions(it)
    written = watch()
    await sessions._try_save(5)
    first = await row()
    player._set_position(50_000)
    await sessions._try_save(5)
    second = await row()
    assert written == ["INSERT", "UPDATE"]
    assert 10_000 <= first.position < 20_000
    assert 50_000 <= second.position < 60_000
    assert second.data == first.data
    assert second.updated_at > first.updated_at

    player.queue.put(track("c"))
    await sessions._try_save(5)
    assert written.pop() == "INSERT"
    assert len(PlayerSnapshot.decode((await row()).data).queue.items) == 2

    await player.stop(clear_queue=True)
    await sessions._try_save(5)
    await sessions._try_save(5)
    assert written == ["INSERT", "UPDATE", "DELETE"]
    assert await stored() == []


@in_database
async def test_a_killed_bot_continues_from_the_last_save(it: World):
    voice = await it.join()
    await fill(voice.player)
    sessions = Sessions(it)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("PikiBot.Modules.Music.core.sessions.SAVE_INTERVAL", 0.2)
        sessions.start()
        async with asyncio.timeout(10):
            while not await stored():
                await asyncio.sleep(0.05)
    assert sessions._saver is not None
    # Nothing is stored when it dies.
    sessions._saver.cancel()
    await voice.leave()

    await Sessions(it).finish()
    player = it.client.player_manager.get(GUILD)
    assert player is not None
    check_filled(player)


@in_database
async def test_deleted_rows_are_written_again(it: World):
    player = (await it.join()).player
    await player.play(track("a"))
    sessions = Sessions(it)
    await sessions._try_save(5)
    async with Database.acquire() as session:
        await session.execute(delete(MODEL))
    await sessions._try_save(5)
    await sessions._try_save(5)
    assert await stored() == [GUILD]


@in_database
async def test_everything_is_written_after_an_error(it: World):
    player = (await it.join()).player
    await player.play(track("a"))
    sessions = Sessions(it)
    await sessions._try_save(5)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Database, "acquire", lambda: 1 / 0)
        await sessions._try_save(5)
    written = watch()
    await sessions._try_save(5)
    assert written == ["INSERT"]


def test_only_voice_channels_are_joined():
    kinds = {CHANNEL: 2, CHANNEL + 1: 0}
    cache = SimpleNamespace(
        guild=lambda _: object(),
        channel=lambda id: rcrd.Channel.from_dict(
            {"id": str(id), "type": kinds[id], "guild_id": str(GUILD), "name": "x"}
        ),
    )
    bot: Any = SimpleNamespace(cache=cache)

    async def run() -> None:
        sessions = PlayerSessions(bot, None)  # ty: ignore
        found = await sessions._find_channel(GUILD, CHANNEL)
        assert found is not None
        assert found.id == CHANNEL
        assert await sessions._find_channel(GUILD, CHANNEL + 1) is None

    asyncio.run(run())


def test_the_bot_closes_when_the_process_is_terminated(monkeypatch: pytest.MonkeyPatch):
    closed: list[bool] = []

    async def start(self: Any, token: str) -> None:
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            closed.append(True)

    monkeypatch.setattr(rcrd.Client, "start", start)

    async def run() -> None:
        handlers: dict[int, Callable[[], None]] = {}
        loop: Any = asyncio.get_running_loop()
        # Windows cannot receive this signal.
        monkeypatch.setattr(
            loop, "add_signal_handler", handlers.__setitem__, raising=False
        )
        monkeypatch.setattr(loop, "remove_signal_handler", handlers.pop, raising=False)
        bot = PikiBot(prefix="!", intents=rcrd.default_intents())
        task = asyncio.create_task(bot.start("token", log_level=None))
        await until(lambda: handlers)
        handlers[signal.SIGTERM]()
        handlers[signal.SIGTERM]()
        await task
        assert not handlers

    asyncio.run(run())
    assert closed == [True]


# ---- commands and panel ------------------------------------------------------------------------


class Chat:
    """The messages and the interactions of a text channel, without Discord."""

    def __init__(self, it: World) -> None:
        self.it = it
        self.messages: dict[int, Any] = {}
        self.edits = 0
        self.private: list[str] = []
        states = lambda _, user: next((s for s in it.states if s.user_id == user), None)  # noqa: E731
        it.bot.cache.voice_state = states
        it.bot.http = None
        self.music = Music(it.bot, it.client)
        self.settings = Settings()
        self.panels = Panels(it.bot, it.client, self.settings)
        self.polls = Polls(it.bot, it.client, self.settings)
        self.roles: dict[int, list[int]] = {}
        self.admins: set[int] = set()

        async def connect(_: int) -> Player:
            return (await it.join()).player

        self.music._connect = connect
        args = self.music, self.panels, self.polls
        self.playback, self.queue = PlaybackBundle(*args), QueueBundle(*args)
        self.panel = PanelBundle(*args)
        self.configuration = SettingsBundle(*args)

    def message(self, _: Any, channel_id: int, message_id: int) -> Any:
        async def edit(components: Any, **__: Any) -> None:
            if message_id not in self.messages:
                raise rcrd.NotFound("gone")
            self.edits += 1
            self.messages[message_id] = components

        async def delete() -> None:
            self.messages.pop(message_id, None)

        return SimpleNamespace(edit=edit, delete=delete)

    def use(
        self,
        user: int = USER,
        message_id: int | None = None,
        values: Any = (),
        flags: int = 0,
    ) -> Any:
        """A command, or a button if there is a message."""

        async def respond(*, components: Any, ephemeral: bool = False, **_: Any) -> Any:
            if ephemeral:
                self.private.append(text_of(components))
                return None
            new = max(self.messages, default=0) + 1
            self.messages[new] = components
            return SimpleNamespace(id=new, channel_id=5)

        async def defer(**_: Any) -> None: ...

        async def edit(*, components: Any, **_: Any) -> None:
            self.messages[message_id or 0] = components

        async def remove() -> None:
            self.messages.pop(message_id or 0, None)

        shown = (
            SimpleNamespace(id=message_id, channel_id=5, flags=flags)
            if message_id
            else None
        )
        return SimpleNamespace(
            guild_id=GUILD,
            author=SimpleNamespace(id=user),
            message=shown,
            values=values,
            member=SimpleNamespace(
                id=user,
                roles=self.roles.get(user, []),
                permissions=rcrd.Permissions(1 << 5 if user in self.admins else 0),
            ),
            respond=respond,
            followup=respond,
            defer=defer,
            edit_original_response=edit,
            delete_original_response=remove,
        )

    def text(self, message_id: int = 1) -> str:
        return text_of(self.messages[message_id])


def text_of(parts: Any) -> str:
    found: list[str] = []

    def walk(item: Any) -> None:
        if isinstance(item, dict):
            if isinstance(content := item.get("content"), str):
                found.append(content)
            item = list(item.values())
        if isinstance(item, list):
            for value in item:
                walk(value)

    walk([part.to_dict() for part in parts])
    return "\n".join(found)


def buttons(parts: Any) -> list[dict[str, Any]]:
    """The buttons and the menus."""
    found: list[dict[str, Any]] = []

    def walk(item: dict[str, Any]) -> None:
        if "custom_id" in item:
            found.append(item)
        for child in item.get("components", []):
            walk(child)

    for part in parts:
        walk(part.to_dict())
    return found


def with_chat(test: Callable[[Chat], Awaitable[None]]) -> Callable[[], None]:
    @in_world
    @wraps(test)
    async def run(it: World) -> None:
        chat = Chat(it)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(messages_module, "partial", chat.message)
            patch.setattr(panels_module, "DELAY", 0.05)
            try:
                await test(chat)
            finally:
                await chat.panels.stop()
                chat.polls.stop()
                await chat.settings.close()

    return run


def results(
    it: World, query: str, *found: str, kind: str = "search", **info: Any
) -> None:
    items: Any = [raw(name, **info) for name in found]
    if kind == "playlist":
        items = {
            "info": {"name": "My list", "selectedTrack": 1},
            "pluginInfo": {},
            "tracks": items,
        }
    for node in it.nodes:
        node.results[query] = {"loadType": kind, "data": items}


def count_components(item: dict[str, Any]) -> int:
    children = [*item.get("components", []), *filter(None, [item.get("accessory")])]
    return 1 + sum(map(count_components, children))


async def play(chat: Chat, song: str, user: int = USER) -> None:
    """Play the first result, as if it was chosen."""
    await chat.playback.play_link(chat.use(user), song)


@with_chat
async def test_play_joins_and_shows_the_panel(chat: Chat):
    # The first source does not have it.
    results(chat.it, "ytsearch:some song", "a", "b", artworkUrl="https://x/y.png")
    await play(chat, "some song")
    player = chat.music.get(GUILD)
    assert names([player.current]) == ["a"]
    assert player.current is not None
    assert player.current.requester == USER
    assert "### a" in chat.text()
    assert f"<@{USER}>" in chat.text()
    # The next ones are announced, and the panel is updated by itself.
    await play(chat, "some song")
    assert "Number 1 in the queue" in chat.text(2)
    await until(
        lambda: any(b["custom_id"] == "mu:jump" for b in buttons(chat.messages[1]))
    )
    await player.skip()
    await until(lambda: "mu:jump" not in str(buttons(chat.messages[1])))


@with_chat
async def test_two_songs_at_once_do_not_skip_each_other(chat: Chat):
    results(chat.it, "ytmsearch:x", "a")
    results(chat.it, "ytmsearch:y", "b")
    await asyncio.gather(play(chat, "x"), play(chat, "y"))
    player = chat.music.get(GUILD)
    assert len(player.queue) == 1
    assert not player.queue.history


@with_chat
async def test_playlists_start_at_the_chosen_song(chat: Chat):
    results(chat.it, "https://x/list", "a", "b", "c", kind="playlist")
    result = await chat.music.play(GUILD, USER, "https://x/list")
    assert names(result.tracks) == ["b", "c"]
    assert "Added **2 songs** from **My list**" in text_of(views.added(result))


@with_chat
async def test_problems_are_explained(chat: Chat):
    with pytest.raises(Problem, match="Nothing was found"):
        await chat.music.play(GUILD, USER, "nothing")
    assert chat.it.client.player_manager.get(GUILD) is None
    with pytest.raises(Problem, match="Join a voice channel"):
        await chat.music.play(GUILD, 99, "nothing")
    with pytest.raises(Problem, match="Nothing is playing"):
        await chat.music.control(GUILD, USER)
    await chat.it.join()
    chat.it.states.append(listener(99, 7))
    with pytest.raises(Problem, match=f"Join <#{CHANNEL}>"):
        await chat.music.control(GUILD, 99)
    with pytest.raises(Problem, match="other people"):
        await chat.music.join(GUILD, 99)


@with_chat
async def test_the_bot_follows_when_it_is_alone(chat: Chat):
    await chat.it.join()
    chat.it.states[1].channel_id = 7
    await chat.music.join(GUILD, USER)
    assert chat.it.left == 1


@with_chat
async def test_every_button_works(chat: Chat):
    results(chat.it, "ytmsearch:x", "a")
    await play(chat, "x")
    player = chat.music.get(GUILD)
    player.queue.put([track("b"), track("c")])

    async def press(name: str, **options: Any) -> None:
        listener = getattr(PanelBundle, name)
        arguments = [None] if options else []
        await listener.callback(
            chat.panel, chat.use(message_id=1, **options), *arguments
        )

    await press("pause")
    assert player.paused
    assert "⏸️ Paused" in chat.text()
    await press("shuffle")
    await press("loop")
    assert player.queue.mode is QueueMode.LOOP_ALL
    assert "Random order" in chat.text()
    await press("shuffle")
    await press("loop")
    # The next song plays even if this one is repeated, and it is not paused anymore.
    await press("skip")
    assert names([player.current]) == ["b"]
    assert not player.paused
    assert "### b" in chat.text()
    await press("previous")
    assert names([player.current]) == ["a"]
    await press("louder")
    await press("quieter")
    await press("quieter")
    assert player.volume == 90
    # The queue changed since the menu was shown.
    player.queue.remove_at(0)
    await press("jump", values=["2:c"])
    assert names([player.current]) == ["c"]
    await press("jump", values=["1:b"])
    assert "not in the queue anymore" in chat.private.pop()
    await press("stop")
    await until(lambda: "The music ended" in chat.text())
    await press("pause")
    assert "Nothing is playing" in chat.private.pop()


@with_chat
async def test_previous_restarts_the_song_first(chat: Chat):
    player = await chat.music.join(GUILD, USER)
    await player.play(track("a"))
    await player.play(track("b"), start=30_000)
    assert names([await chat.music.previous(player)]) == ["b"]
    assert player.position < 1000
    assert names([await chat.music.previous(player)]) == ["a"]


@with_chat
async def test_queue_commands(chat: Chat):
    player = await chat.music.join(GUILD, USER)
    await player.play(track("a"))
    player.queue.put([track(name) for name in "bcd"])

    async def run(command: Any, *args: Any) -> str:
        await command.callback(chat.queue, chat.use(), *args)
        return chat.private.pop()

    await run(QueueBundle.move, 3, 1)
    assert names(player.queue) == ["d", "b", "c"]
    await run(QueueBundle.remove, 2)
    assert names(player.queue) == ["d", "c"]
    await run(QueueBundle.jump, 2)
    assert names([player.current]) == ["c"]
    assert "Repeating the queue" in await run(QueueBundle.loop, "loop_all")
    assert "Related songs" in await run(QueueBundle.autoplay, None)
    assert player.autoplay_settings.mode is AutoPlayMode.ENABLED
    await run(QueueBundle.clear)
    assert not player.queue


@with_chat
async def test_only_the_last_suggestions_are_searched(chat: Chat):
    results(chat.it, "ytmsearch:hello", "a", uri="https://x/a")
    use = chat.use()
    answers = await asyncio.gather(
        *(chat.playback.suggest_songs(use, text) for text in ("hel", "hell", "hello"))
    )
    assert [len(answer) for answer in answers] == [0, 0, 1]
    assert answers[2][0].value == "https://x/a"
    assert [query for node in chat.it.nodes for query in node.searches] == [
        "ytmsearch:hello"
    ]


@with_chat
async def test_a_search_shows_what_to_choose(chat: Chat):
    results(
        chat.it,
        "ytmsearch:some song",
        "a",
        "a",
        uri="https://x/a",
        artworkUrl="https://x/y.png",
    )
    results(chat.it, "https://x/a", "a", kind="track")
    for node in chat.it.nodes:
        node.results["https://x/a"]["data"] = raw("a", uri="https://x/a")
    await PlaybackBundle.play.callback(chat.playback, chat.use(), "some song")
    # Nothing happens until something is chosen, and only who searched sees it.
    assert chat.it.client.player_manager.get(GUILD) is None and not chat.messages
    assert "Choose a song" in chat.private[0] and "**1.**" in chat.private[0]
    assert "**2.**" not in chat.private[0]
    chosen = ["https://x/a"]

    private = rcrd.MessageFlags.EPHEMERAL
    pick = PanelBundle.pick.callback
    await pick(chat.panel, chat.use(99, 50, chosen), None, USER, "play")
    assert "Only who searched" in chat.private[1]
    await pick(chat.panel, chat.use(USER, 50, chosen, private), None, USER, "play")
    player = chat.music.get(GUILD)
    assert names([player.current]) == ["a"] and player.panel == (5, 1)
    assert "### [a]" in chat.text(1) and "Added" in chat.text(50)
    # The next ones are announced. From the panel, they are not.
    await pick(chat.panel, chat.use(USER, 50, chosen, private), None, USER, "play")
    assert 50 not in chat.messages and "Number 1 in the queue" in chat.text(
        max(chat.messages)
    )
    count = len(chat.messages)
    await pick(chat.panel, chat.use(USER, 60, chosen, private), None, USER, "panel")
    assert len(chat.messages) == count + 1 and "Number 2" in chat.text(60)

    await PanelBundle.on_add.callback(chat.panel, chat.use(USER, 1), "some song")
    assert "Choose a song" in chat.private[-1] and len(player.queue) == 2
    await PanelBundle.on_add.callback(chat.panel, chat.use(USER, 1), "https://x/a")
    assert len(player.queue) == 3


@with_chat
async def test_a_deleted_panel_is_forgotten(chat: Chat):
    results(chat.it, "ytmsearch:x", "a")
    await play(chat, "x")
    player = chat.music.get(GUILD)
    chat.messages.clear()
    player.volume = 10
    chat.panels.refresh(player)
    await until(lambda: player.panel is None)
    await play(chat, "x")
    assert "### a" in chat.text()


@with_chat
async def test_the_bar_moves_without_extra_edits(chat: Chat):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(panels_module, "REFRESH", 0.1)
        results(chat.it, "ytmsearch:x", "a")
        await play(chat, "x")
        player = chat.music.get(GUILD)
        await until(lambda: "`0:01`" in chat.text())
        await chat.music.pause(player)
        chat.panels.refresh(player)
        await until(lambda: "Paused" in chat.text())
        edits = chat.edits
        await asyncio.sleep(0.5)
        assert chat.edits == edits


@with_chat
async def test_the_panel_survives_a_restart(chat: Chat):
    results(chat.it, "ytmsearch:x", "a")
    await play(chat, "x")
    player = chat.music.get(GUILD)
    snapshot = PlayerSnapshot.decode(player.create_snapshot().encode())
    assert snapshot.panel == player.panel == (5, 1)
    player.panel = None
    chat.messages[1] = views.ended()
    snapshot.playback.paused = True
    await player.load_snapshot(snapshot)
    await until(lambda: "Paused" in chat.text())


@pytest.mark.parametrize("count", [0, 1, 300])
def test_messages_fit_in_discord(count: int):
    @in_world
    async def run(it: World) -> None:
        player = (await it.join()).player
        name = "[x](https://evil) **@everyone** " * 30
        info = {
            "author": name,
            "uri": "https://x/" + "a" * 150,
            "artworkUrl": "https://x/y.png",
        }
        if count:
            await player.play(track("a" * 300, title=name, **info))
            player.queue.put(
                [track(str(n), title=name, **info) for n in range(count - 1)]
            )
        bot = PikiBot(prefix="!", intents=rcrd.default_intents())
        no: Any = None
        bot.add(PanelBundle(no, no, no))
        bot.add(SettingsBundle(no, no, no))
        for parts in (
            views.player_panel(player, "⚠️ notice"),
            views.queue_page(player, 0),
            views.queue_page(player, 99),
            views.choices(
                [
                    track("a", title=name, **info | {"uri": "https://x/" + str(n)})
                    for n in range(9)
                ],
                2**63,
                "panel",
            ),
            views.settings(GuildOptions(skip_votes="7"), admin=True),
            views.player_panel(player, None, PanelOptions(artwork=Artwork.LARGE)),
        ):
            assert len(text_of(parts)) <= 4000
            assert sum(count_components(part.to_dict()) for part in parts) <= 40
            found = buttons(parts)
            assert len({item["custom_id"] for item in found}) == len(found)
            for item in found:
                assert len(item["custom_id"]) <= 100
                kind = rcrd.ComponentType(item["type"])
                matches = [
                    listener
                    for listener in bot._component_listeners
                    if listener.match(item["custom_id"], kind) is not None
                ]
                assert len(matches) == 1, item["custom_id"]
                options = item.get("options", [])
                assert len(options) <= 25
                for option in options:
                    assert all(
                        len(option.get(key) or "") <= 100
                        for key in ("label", "value", "description")
                    )

    run()


def test_commands_are_only_in_groups():
    no: Any = None
    playback, queue = PlaybackBundle(no, no, no), QueueBundle(no, no, no)
    playback.music_group.include(queue, SettingsBundle(no, no, no))
    data = playback.music_group.to_dict()
    assert data["name"] == "music"
    found = [data]
    for item in found:
        assert "-" not in item["name"]
        found += item.get("options", [])
    assert [item["name"] for item in data["options"] if item["type"] == 2] == ["queue"]


def test_the_module_can_be_loaded_again(monkeypatch: pytest.MonkeyPatch):
    """With the commands, the panels and everything else."""

    async def run() -> None:
        node = Node("default-node-1")
        await node.start()
        monkeypatch.setenv("LAVALINK_NODE_COUNT", "1")
        for name, value in (
            ("HOST", "127.0.0.1"),
            ("PORT", node.port),
            ("PASSWORD", "pw"),
        ):
            monkeypatch.setenv(f"LAVALINK_NODE_1_SERVER_{name}", str(value))
        monkeypatch.setattr(PikiBot, "user", SimpleNamespace(id=ME))
        bot = PikiBot(prefix="!", intents=rcrd.default_intents())
        listeners = len(bot._component_listeners)
        try:
            for _ in range(2):
                await main.setup(bot)
                assert any(item.name == "music" for item in bot.commands.walk())
                await main.teardown(bot)
                assert not any(item.name == "music" for item in bot.commands.walk())
                assert len(bot._component_listeners) == listeners
        finally:
            await node.stop()

    asyncio.run(run())


# ---- votes and settings ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rule", "listeners", "needed"),
    [
        ("off", 9, 1), ("50%", 1, 1), ("50%", 2, 1), ("50%", 3, 2), ("50%", 4, 2),
        ("66%", 3, 2), ("100%", 3, 3), ("3", 2, 2), ("3", 9, 3), ("nonsense", 9, 1),
    ],
)  # fmt: skip
def test_votes_needed(rule: str, listeners: int, needed: int):
    assert votes_needed(rule, listeners) == needed


def test_rules_and_options_are_checked():
    assert all(map(is_rule, ("off", "1%", "100%", "1", "100")))
    assert not any(map(is_rule, ("", "0", "0%", "101%", "-1", "50 %", "off%", "1.5")))
    assert load_panel({"artwork": "huge"}) == PanelOptions()
    assert load_panel({"artwork": "large", "unknown": 1}).artwork is Artwork.LARGE


async def crowd(chat: Chat, count: int = 4) -> Player:
    """Play three songs for some people, who are USER, 11, 12…"""
    chat.it.states += [listener(USER + number) for number in range(1, count)]
    player = await chat.music.join(GUILD, USER)
    await player.play(track("a"))
    player.queue.put([track("b"), track("c")])
    return player


async def press(
    chat: Chat, name: str, user: int = USER, message: int = 1, *args: Any
) -> None:
    listener = getattr(PanelBundle, name)
    await listener.callback(chat.panel, chat.use(user, message), *args)


def poll_id(chat: Chat) -> str:
    return next(iter(chat.polls._polls.values())).id


@with_chat
async def test_skipping_needs_votes(chat: Chat):
    player = await crowd(chat)
    await PlaybackBundle.skip.callback(chat.playback, chat.use())
    assert names([player.current]) == ["a"]
    assert "**1 of 2 votes**" in chat.text(1)
    vote = poll_id(chat)
    # Voting twice, from another channel or against it is not enough.
    await press(chat, "vote", USER, 1, vote, "yes")
    await press(chat, "vote", 99, 1, vote, "yes")
    assert "Only the people listening" in chat.private.pop()
    await press(chat, "vote", 11, 1, vote, "no")
    assert names([player.current]) == ["a"]
    assert "**1 of 2 votes**" in chat.text(1)
    # They can change their mind.
    await press(chat, "vote", 11, 1, vote, "yes")
    assert names([player.current]) == ["b"]
    assert "Playing b" in chat.text(1)
    await press(chat, "vote", 12, 1, vote, "yes")
    assert "already ended" in chat.private.pop()
    assert names([player.current]) == ["b"]


@with_chat
async def test_the_same_button_counts_as_a_vote(chat: Chat):
    player = await crowd(chat)
    chat.messages[1] = views.ended()
    await press(chat, "skip")
    await press(chat, "stop", 11)
    assert "another vote" in chat.private.pop()
    await press(chat, "skip", 11)
    assert names([player.current]) == ["b"]
    assert "Playing b" in chat.text(2)


@with_chat
async def test_a_vote_can_be_lost(chat: Chat):
    player = await crowd(chat)
    await PlaybackBundle.skip.callback(chat.playback, chat.use())
    vote = poll_id(chat)
    for user in (11, 12, 13):
        await press(chat, "vote", user, 1, vote, "no")
    assert "The song stays" in chat.text(1)
    assert names([player.current]) == ["a"]


@with_chat
async def test_votes_end(chat: Chat):
    player = await crowd(chat)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(polls_module, "DURATION", 0.1)
        await PlaybackBundle.skip.callback(chat.playback, chat.use())
        await until(lambda: "The time ended" in chat.text(1))
    await PlaybackBundle.skip.callback(chat.playback, chat.use())
    await player.skip()
    await until(lambda: "already ended" in chat.text(2))
    assert names([player.current]) == ["b"]


@with_chat
async def test_votes_follow_who_is_listening(chat: Chat):
    player = await crowd(chat, 6)
    await PlaybackBundle.skip.callback(chat.playback, chat.use())
    assert "1 of 3 votes" in chat.text(1)
    chat.it.states[2].self_deaf = chat.it.states[3].deaf = True
    await chat.polls.recheck(GUILD)
    assert "1 of 2 votes" in chat.text(1)
    del chat.it.states[4:]
    await chat.polls.recheck(GUILD)
    assert names([player.current]) == ["b"]


@with_chat
async def test_going_back_does_what_was_voted(chat: Chat):
    player = await crowd(chat)
    await player.skip()
    await PlaybackBundle.previous.callback(chat.playback, chat.use())
    assert "go back to a" in chat.text(1)
    # By now, the button would restart the song.
    player._set_position(60_000)
    await press(chat, "vote", 11, 1, poll_id(chat), "yes")
    assert names([player.current]) == ["a"]


@with_chat
async def test_jumping_and_stopping_need_votes_too(chat: Chat):
    player = await crowd(chat)
    await QueueBundle.jump.callback(chat.queue, chat.use(), 2)
    player.queue.remove_at(0)
    await press(chat, "vote", 11, 1, poll_id(chat), "yes")
    assert names([player.current]) == ["c"]
    await PlaybackBundle.stop.callback(chat.playback, chat.use())
    assert chat.it.left == 0
    await press(chat, "vote", 11, 2, poll_id(chat), "yes")
    assert chat.it.left == 1


@in_database
async def test_djs_do_not_need_votes(it: World):
    @with_chat_in(it)
    async def run(chat: Chat) -> None:
        await chat.settings.save(GUILD, dj_roles=[500])
        chat.roles[11] = [500]
        chat.admins.add(12)
        player = await crowd(chat)
        await PlaybackBundle.skip.callback(chat.playback, chat.use(11))
        assert names([player.current]) == ["b"]
        await PlaybackBundle.skip.callback(chat.playback, chat.use(12))
        assert names([player.current]) == ["c"]
        # Without votes, everybody can.
        await chat.settings.save(GUILD, previous_votes="off")
        await PlaybackBundle.previous.callback(chat.playback, chat.use())
        assert names([player.current]) == ["b"]

    await run()


@in_database
async def test_settings_can_be_changed(it: World):
    @with_chat_in(it)
    async def run(chat: Chat) -> None:
        async def change(name: str, *values: str, user: int = USER) -> None:
            use = chat.use(user, 1, values)
            if name == "dj":
                await SettingsBundle.set_djs.callback(chat.configuration, use, None)
            else:
                await SettingsBundle.change.callback(
                    chat.configuration, use, None, name
                )

        await change("skip", "off")
        assert "Only the DJs" in chat.private.pop()
        chat.admins.add(12)
        await change("dj", "500", str(GUILD), user=12)
        assert (await chat.settings.get(GUILD)).dj_roles == {500}
        # A DJ can change everything else, but not who the DJs are.
        chat.roles[USER] = [500]
        await change("dj", "501")
        assert "Manage Server" in chat.private.pop()
        await change("skip", "3")
        await change("previous", "nonsense")
        assert "not valid" in chat.private.pop()
        await change("shows", "bar", "repost")
        await change("artwork", "large")
        await change("color", "16777215")
        assert await chat.settings.get(GUILD) == GuildOptions(
            dj_roles=frozenset({500}),
            skip_votes="3",
            panel=PanelOptions(
                artwork=Artwork.LARGE, color=0xFFFFFF, requester=False, upcoming=False,
                volume=False, repost=True,
            ),
        )  # fmt: skip
        assert not chat.private

    await run()


def with_chat_in(it: World) -> Callable[[Callable[[Chat], Awaitable[None]]], Any]:
    """Like ``with_chat``, in a world that already exists."""

    def decorator(test: Callable[[Chat], Awaitable[None]]) -> Any:
        async def run() -> None:
            async with Database.acquire() as session:
                await session.execute(delete(GUILD_MODEL))
            chat = Chat(it)
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(messages_module, "partial", chat.message)
                try:
                    await test(chat)
                finally:
                    await chat.panels.stop()
                    chat.polls.stop()
                    await chat.settings.close()

        return run

    return decorator


@with_chat
async def test_the_player_can_be_sent_again_with_every_song(chat: Chat):
    async def get(_: int) -> GuildOptions:
        return GuildOptions(panel=PanelOptions(repost=True, bar=False, volume=False))

    async def send(_: Any, parts: Any) -> Any:
        return await chat.use().respond(components=parts)

    chat.settings.get = get
    chat.panels._send = send
    results(chat.it, "ytmsearch:x", "a")
    await play(chat, "x")
    player = chat.music.get(GUILD)
    player.queue.put(track("b"))
    await player.skip()
    await until(lambda: 2 in chat.messages and 1 not in chat.messages)
    assert player.panel == (5, 2)
    assert "### b" in chat.text(2)
    assert "🔘" not in chat.text(2)


def test_custom_emojis(monkeypatch: pytest.MonkeyPatch, tmp_path: Any):
    monkeypatch.setattr(icons, "ASSETS", tmp_path)
    monkeypatch.setattr(icons, "_custom", {})
    created: list[str] = []

    async def fetch() -> list[Any]:
        return [SimpleNamespace(name="music_pause", id=1)]

    async def create(name: str, image: str) -> Any:
        assert image.startswith("data:image/png;base64,")
        created.append(name)
        return SimpleNamespace(name=name, id=1 + len(created))

    http = SimpleNamespace(
        fetch_application_emojis=fetch, create_application_emoji=create
    )
    bot: Any = SimpleNamespace(http=http)
    asyncio.run(icons.load(bot))
    assert icons.icon("pause") == "⏸️"
    assert icons.progress(0).startswith("🔘")
    for name in ("pause", "unknown", *icons.BAR):
        (tmp_path / f"{name}.png").write_bytes(b"x")
    asyncio.run(icons.load(bot))
    assert icons.icon("pause") == "<:music_pause:1>"
    assert icons.icon("play") == "▶️"
    assert len(created) == len(icons.BAR)

    def bar(done: float) -> list[str]:
        return [
            part.split(":")[1][10:] for part in icons.progress(done).split(">")[:-1]
        ]

    assert bar(0) == ["start", *["middle_empty"] * 10, "end_empty"]
    assert bar(0.5)[5:8] == ["middle", "middle_half", "middle_empty"]
    assert bar(1) == ["start", *["middle"] * 10, "end"]


# ---- the dashboard -----------------------------------------------------------------------------

LIVE: Any = MusicLive
ACTION: Any = MusicAction


async def live() -> Any:
    async with Database.acquire() as session:
        query = select(LIVE.data, LIVE.position, LIVE.updated_at).where(
            LIVE.guild_id == GUILD
        )
        return (await session.execute(query)).first()


async def ask(remote: Remote, kind: str, user: int = USER, **data: Any) -> str | None:
    """Ask for something like the dashboard does. Returns the error."""
    async with Database.acquire() as session:
        action_id = await session.scalar(
            insert(ACTION)
            .values(guild_id=GUILD, actor_id=user, kind=kind, data=data)
            .returning(ACTION.id)
        )

    async def status() -> Any:
        async with Database.acquire() as session:
            query = select(ACTION.status, ACTION.error).where(ACTION.id == action_id)
            return (await session.execute(query)).first()

    async with asyncio.timeout(20):
        while (found := await status()) is not None:
            if found.status == "failed":
                return found.error
            await asyncio.sleep(0.02)
    return None


def with_remote(
    test: Callable[[Chat, Remote], Awaitable[None]],
) -> Callable[[str], None]:
    async def in_it(it: World) -> None:
        @with_chat_in(it)
        async def run(chat: Chat) -> None:
            it.bot.switches = SimpleNamespace(is_enabled=enabled)
            it.bot.cache.member = lambda *_: SimpleNamespace(
                display_name="Alex\0", user=SimpleNamespace(bot=False)
            )
            it.bot.cache.channel = lambda _: SimpleNamespace(name="Lounge")
            async with Database.acquire() as session:
                # What a bot that was killed would leave.
                await session.execute(delete(LIVE))
                await session.execute(
                    insert(LIVE).values(guild_id=5, data={}, position=0)
                )
                await session.execute(
                    insert(ACTION).values(guild_id=5, actor_id=1, kind="stop")
                )
            remote = Remote(it.bot, it.client, chat.music, chat.panels, chat.polls)
            Database.events.start(os.environ["TEST_DATABASE_URL"])
            remote.start()
            try:
                await until(lambda: remote._ready)
                await test(chat, remote)
            finally:
                await remote.stop()
                await Database.events.close()
                assert await live() is None

        async def enabled(*_: Any) -> bool:
            return test.__name__ != "test_nothing_is_done_while_it_is_off"

        await run()

    in_it.__name__ = test.__name__  # ty: ignore[missing-attribute]
    return in_database(in_it)


@with_remote
async def test_the_dashboard_controls_the_music(chat: Chat, remote: Remote):
    results(chat.it, "ytmsearch:x", "a", artworkUrl="https://x/y.png")
    # Without a player, the bot has to know where to go.
    assert "voice channel" in (await ask(remote, "add", 999, query="x") or "")
    assert (
        await ask(remote, "pause", value=True)
        == "Nothing is playing. Start with `/music play`."
    )
    assert await ask(remote, "add", query="x") is None
    row = await live()
    assert (
        row.data["track"]["title"] == "a" and row.data["track"]["requester"] == "Alex"
    )
    assert (row.data["channel"], row.data["queue"], row.data["paused"]) == (
        "Lounge",
        [],
        False,
    )

    # With one, whoever asks does not have to be there.
    for name in ("b", "c", "d"):
        results(chat.it, f"ytmsearch:{name}", name)
        assert await ask(remote, "add", 999, query=name) is None
    player = chat.music.get(GUILD)
    assert names(player.queue) == ["b", "c", "d"]
    assert await ask(remote, "move", position=3, song="d", to=1) is None
    # The position is from before, but it is still the same song.
    assert await ask(remote, "remove", position=1, song="b") is None
    assert names(player.queue) == ["d", "c"]
    assert await ask(remote, "remove", position=1, song="b") == (
        "That song is not in the queue anymore."
    )
    for kind, value, name in (
        ("pause", True, "paused"),
        ("volume", 40, "volume"),
        ("shuffle", True, "shuffle"),
        ("loop", "loop_all", "loop"),
        ("autoplay", True, "autoplay"),
    ):
        value = QueueMode.LOOP_ALL.value if kind == "loop" else value
        assert await ask(remote, kind, value=value) is None
        assert (await live()).data[name] == value
    assert await ask(remote, "shuffle", value=False) is None

    assert await ask(remote, "skip", song="a") is None
    assert (await live()).data["track"]["id"] == "d"
    # It translates the errors by itself, so the language of the server does not change them.
    chat.it.translator, chat.it.locale = (
        Translator(path=LOCALES, default_locale="es"),
        "es",
    )
    assert await ask(remote, "skip", song="a") == "The song has already changed."
    assert "no está en la cola" not in (
        await ask(remote, "jump", position=1, song="gone") or ""
    )
    assert await ask(remote, "jump", position=1, song="c") is None
    assert names([player.current]) == ["c"]
    assert await ask(remote, "clear") is None
    assert (
        await ask(remote, "nonsense")
        == await ask(remote, "move")
        == "That cannot be done."
    )
    assert await ask(remote, "stop") is None
    assert await live() is None


@with_remote
async def test_the_dashboard_searches(chat: Chat, remote: Remote):
    results(
        chat.it, "ytmsearch:x", "a", uri="https://x/a", artworkUrl="https://x/y.png"
    )
    # Not in a channel, as nothing is played yet.
    async with Database.acquire() as session:
        action_id = await session.scalar(
            insert(ACTION)
            .values(guild_id=GUILD, actor_id=999, kind="search", data={"query": "x"})
            .returning(ACTION.id)
        )
    found: Any = None
    async with asyncio.timeout(10):
        while found is None or found.status != "done":
            await asyncio.sleep(0.02)
            async with Database.acquire() as session:
                query = select(ACTION.status, ACTION.data, ACTION.result)
                found = (
                    await session.execute(query.where(ACTION.id == action_id))
                ).first()
    assert found.data == {}
    assert [(song["title"], song["url"], song["artwork"]) for song in found.result] == [
        ("a", "https://x/a", "https://x/y.png")
    ]
    assert "Nothing was found" in (await ask(remote, "search", query="nothing") or "")
    assert await live() is None


@with_remote
async def test_only_what_changes_is_written(chat: Chat, remote: Remote):
    voice = await chat.it.join()
    await voice.player.add([track("a"), track("b")])
    await until(lambda: GUILD in remote._written)
    await remote.write(GUILD)
    before = (await live()).updated_at
    await remote.write(GUILD)
    assert (await live()).updated_at == before
    await voice.player.seek(50_000)
    await remote.write(GUILD)
    assert (await live()).position >= 50_000
    await voice.leave()
    await until(lambda: GUILD not in remote._written)
    async with Database.acquire() as session:
        assert await session.scalar(select(LIVE.guild_id)) is None


@with_remote
async def test_nothing_is_done_while_it_is_off(chat: Chat, remote: Remote):
    assert await ask(remote, "add", query="x") == "Music is turned off in this server."


@with_remote
async def test_late_actions_are_not_done(chat: Chat, remote: Remote):
    voice = await chat.it.join()
    await voice.player.add([track("a")])
    async with Database.acquire() as session:
        await session.execute(
            insert(ACTION).values(
                guild_id=GUILD,
                actor_id=USER,
                kind="stop",
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )
    await asyncio.sleep(0.5)
    assert chat.it.client.player_manager.get(GUILD) is not None


# ---- languages ---------------------------------------------------------------------------------


def shown(data: Any) -> list[str]:
    """Every text that people see, also the ones of the buttons and the menus."""
    if isinstance(data, list):
        return [text for item in data for text in shown(item)]
    if not isinstance(data, dict):
        return []
    found = [
        data[key]
        for key in ("content", "label", "placeholder", "description", "title")
        if isinstance(data.get(key), str)
    ]
    return found + [text for value in data.values() for text in shown(value)]


@pytest.mark.parametrize("locale", [None, *sorted(p.name for p in LOCALES.iterdir())])
def test_everything_is_translated(locale: str | None) -> None:
    """Without a language, every translation is marked, to find the texts that do not have one."""

    @with_chat
    async def run(chat: Chat) -> None:
        it = chat.it
        it.locale = locale or "marked"
        it.translator = (
            Translator(path=LOCALES, default_locale="en")
            if locale
            else SimpleNamespace(translate_sync=lambda text, *_, **__: f"«{text}»")
        )
        seen: list[str] = []

        def look(parts: Any) -> None:
            data = [part.to_dict() for part in parts]
            assert sum(map(count_components, data)) <= 40
            for item in buttons(parts):
                assert len(item.get("label") or "") <= 80
                assert len(item.get("placeholder") or "") <= 150
                for option in item.get("options", []):
                    assert len(option["label"]) <= 100
            seen.extend(shown(data))

        def everything() -> str:
            return "\n".join(text_of(parts) for parts in chat.messages.values())

        def look_around() -> None:
            for parts in chat.messages.values():
                look(parts)
            seen.extend(chat.private)
            chat.private.clear()

        async def use(call: Any) -> None:
            """Like the bot does, which sets the language of the commands and the buttons."""
            with it.bot.use_locale(it.locale):
                try:
                    await call
                except Exception as error:
                    seen.append(error_text(error))
            look_around()

        queue, panel, own = chat.queue, chat.panel, chat.playback
        results(it, "ytmsearch:x", "a", "b", kind="playlist")
        await use(PanelBundle.pause.callback(panel, chat.use(USER, 9)))
        await use(own.play_link(chat.use(), "x"))
        player = chat.music.get(GUILD)
        await use(own.play_link(chat.use(), "x"))
        results(it, "ytmsearch:y", "c")
        await use(own.play_link(chat.use(), "y"))
        await use(QueueBundle.shuffle.callback(queue, chat.use(), True))
        await use(QueueBundle.autoplay.callback(queue, chat.use(), True))
        for mode in QueueMode:
            await use(QueueBundle.loop.callback(queue, chat.use(), mode.value))
        await use(QueueBundle.autoplay.callback(queue, chat.use(), False))
        await use(QueueBundle.move.callback(queue, chat.use(), 1, 2))
        await use(QueueBundle.move.callback(queue, chat.use(), 99, 2))
        await use(PlaybackBundle.pause.callback(own, chat.use()))
        await use(PlaybackBundle.resume.callback(own, chat.use()))
        await use(PlaybackBundle.volume.callback(own, chat.use(), 50))
        await use(PlaybackBundle.join.callback(own, chat.use()))
        await use(PlaybackBundle.join.callback(own, chat.use(99)))
        await use(SettingsBundle.settings.callback(chat.configuration, chat.use()))

        forms: list[Any] = []

        async def send_modal(_: str, title: str, fields: Any) -> None:
            forms.append(title)
            for field in map(rcrd.Label.to_dict, fields):
                assert len(field["label"]) <= 45
                forms.extend(shown(field))

        await use(
            PanelBundle.add.callback(panel, SimpleNamespace(send_modal=send_modal))
        )
        assert len(forms) >= 3 and len(forms[0]) <= 45
        seen += forms

        with it.bot.use_locale(it.locale):
            live = track("live", isStream=True)
            look(views.queue_page(player, 0))
            look(views.choices([live], USER, "panel"))
            look(views.settings(GuildOptions(skip_votes="7"), admin=False))

        # Nobody uses anything from here: the bot changes the messages by itself.
        chat.panels._notices[GUILD] = ("a", panels_module.monotonic())
        player.queue.clear()
        player.queue.put([live])
        await player.skip()
        text = "«⚠️ {song} could not be played.»"
        wanted = (
            text if locale is None else it.translator.translate_sync(text[1:-1], locale)
        )
        await until(lambda: wanted.format(song="a") in everything())
        look_around()

        it.states += [listener(USER + number) for number in range(1, 4)]
        player.queue.put([track("b")])
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(polls_module, "DURATION", 0.1)
            for bundle, command in (
                (own, PlaybackBundle.skip),
                (own, PlaybackBundle.previous),
                (own, PlaybackBundle.stop),
            ):
                await use(command.callback(bundle, chat.use()))
                await until(lambda: not chat.polls._polls)
                await asyncio.sleep(0.05)
                look_around()
            await use(QueueBundle.jump.callback(queue, chat.use(), 1))
            await until(lambda: not chat.polls._polls)
        await use(PlaybackBundle.skip.callback(own, chat.use()))
        it.states[1:] = [listener(USER)]  # the vote is decided because the others leave
        await chat.polls.recheck(GUILD)
        look_around()
        await chat.music.stop(player)
        ended = "⏹️"
        await until(lambda: ended in everything())
        look_around()

        if locale is None:
            for text in seen:
                left = re.sub(
                    r"<[^>]*>|\b(someone|My list|live|a|b|c)\b(?![^«]*»)", "", text
                )
                while left != (left := re.sub(r"«[^«»]*»", "", left)):
                    pass
                assert not re.search(r"[^\W\d_]{2}", left), text
        else:
            catalog = it.translator.load_catalog(locale, "messages")
            assert seen and catalog.gettext("Queue") != "Queue"
            for text in seen:
                assert "{" not in text

    run()
