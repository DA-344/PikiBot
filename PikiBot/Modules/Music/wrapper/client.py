"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""
from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any

import lavalink
import msgspec
import rcrd
from lavalink.transport import Transport

from .cache import SLRUCache
from .errors import NoAvailableNode, NotConnected
from .player import NODE_ERRORS, Player
from .settings import (
    AutoPlaySettings,
    CacheSettings,
    HistorySettings,
    InactivitySettings,
)

if TYPE_CHECKING:
    from PikiBot.API import Bot

_log = logging.getLogger(__name__)
_URL = re.compile(r"https?://", re.IGNORECASE)

type Connectable = rcrd.VoiceChannel | rcrd.StageChannel | rcrd.VoiceChannelRef


def node_penalty(node: lavalink.Node) -> float:
    player_penalty = node.stats.playing_players
    cpu_penalty = 1.05 ** (100 * node.stats.system_load) * 10 - 10

    null_frame_penalty = 0.0
    deficit_frame_penalty = 0.0

    if node.stats.frames_nulled:
        null_frame_penalty = (
            (1.03 ** (500 * (node.stats.frames_nulled / 3000))) * 300 - 300
        ) * 2
    if node.stats.frames_deficit:
        deficit_frame_penalty = (
            1.03 ** (500 * (node.stats.frames_deficit / 3000))
        ) * 600 - 600

    return player_penalty + cpu_penalty + null_frame_penalty + deficit_frame_penalty


class _Transport(Transport):
    """Ignores the events of the players that are now in another node.

    Lavalink.py only does this with the position. Without it, a track that ends in the old node
    while it is moved would skip the one that is being played in the new node.
    """

    __slots__ = ()

    async def _handle_event(self, data: dict[str, Any]) -> None:
        player = self.client.player_manager.get(int(data["guildId"]))
        if player is None or player.node is self._node:
            await super()._handle_event(data)


class LavalinkClient(lavalink.Client[Player]):
    """The client of the Lavalink nodes, with the settings that new players start with."""

    def __init__(
        self,
        bot: Bot,
        *,
        cache_settings: CacheSettings | None = None,
        history_settings: HistorySettings | None = None,
        autoplay_settings: AutoPlaySettings | None = None,
        inactivity_settings: InactivitySettings | None = None,
    ) -> None:
        if bot.user is None:
            raise RuntimeError("The bot has to be logged in to use Lavalink.")
        super().__init__(bot.user.id, player=Player)
        self.bot = bot
        self.history_settings = history_settings or HistorySettings()
        self.autoplay_settings = autoplay_settings or AutoPlaySettings()
        self.inactivity_settings = inactivity_settings or InactivitySettings()
        self._searches: SLRUCache[str, str] = SLRUCache(cache_settings)
        self.add_event_hook(self._recover_players, event=lavalink.NodeReadyEvent)

    def add_node(self, *args: Any, **kwargs: Any) -> lavalink.Node:
        """Add a node and connect to it. See :meth:`lavalink.Client.add_node`."""
        node = super().add_node(*args, **kwargs)
        # Lavalink.py has no way to choose the class.
        node._transport.__class__ = _Transport
        return node

    def get_ready_nodes(self) -> list[lavalink.Node]:
        """Get the nodes that can have players, from best to worst."""
        return sorted(
            (node for node in self.nodes if node.available and node.session_id),
            key=node_penalty,
        )

    def get_best_node(self, endpoint: str | None = None) -> lavalink.Node:
        """Get the node with the least load.

        Parameters
        ----------
        endpoint: :class:`str` | :data:`None`
            The voice server of Discord. The nodes in its region are preferred.
        """
        nodes = self.get_ready_nodes()
        if not nodes:
            raise NoAvailableNode("No available Lavalink nodes to connect to.")
        region = self.node_manager.get_region(endpoint) if endpoint else None
        return next((node for node in nodes if node.region == region), nodes[0])

    async def search(
        self,
        query: str,
        *,
        source: str | None = "ytsearch",
        node: lavalink.Node | None = None,
    ) -> lavalink.LoadResult:
        """Search for tracks, or load the ones of a URL. The results are cached.

        Parameters
        ----------
        query: :class:`str`
            What to search for, or a URL.
        source: :class:`str` | :data:`None`
            Where to search, such as ``"ytsearch"`` or ``"spsearch"``. This is ignored for URLs. Use
            ``None`` if the query already has it.
        node: :class:`lavalink.Node` | :data:`None`
            The node to use. Defaults to the best one.
        """
        if source is not None and not _URL.match(query):
            query = f"{source.removesuffix(':')}:{query}"

        # The response is cached as text because tracks are mutable: everybody gets their own.
        cached = self._searches.get(query)
        text = cached
        if text is None:
            node = node or self.get_best_node()
            text = await node.request("GET", "loadtracks", params={"identifier": query}, to=str)

        # Lavalink.py decodes with the json module, which is slower for long playlists.
        result = lavalink.LoadResult.from_dict(msgspec.json.decode(text))
        if cached is None and result.tracks:
            self._searches.put(query, text)
        return result

    async def _recover_players(self, event: lavalink.NodeReadyEvent) -> None:
        """Move the players that no node accepted before."""
        for player in list(self.players.values()):
            if player._interrupted:
                await player.change_node(event.node)


_client: LavalinkClient | None = None


def get_client() -> LavalinkClient:
    """Get the client of the module."""
    if _client is None:
        raise NotConnected("The music module is not loaded.")
    return _client


def set_client(client: LavalinkClient | None) -> None:
    """Set the client of the module, or remove it with ``None``."""
    global _client
    _client = client


class VoiceClient(rcrd.VoiceProtocol):
    """Custom voice client for PikiBot that uses lavalink for music playback.

    .. code-block:: python3

        voice = await channel.connect(cls=VoiceClient, self_deaf=True)
        result = await get_client().search("never gonna give you up")
        await voice.player.play(result.tracks[0])
    """

    @property
    def player(self) -> Player:
        """The player of the server."""
        guild_id = self.channel.guild_id
        player = get_client().player_manager.get(guild_id) if guild_id is not None else None
        if player is None:
            raise NotConnected("The bot is not playing music in this server.")
        return player

    async def connect(self, info: rcrd.VoiceConnectionInfo) -> None:
        """Create the player, or give it the new voice server if Discord changed it."""
        client = get_client()
        is_new = client.player_manager.get(info.guild_id) is None
        player = client.player_manager.create(
            guild_id=info.guild_id,
            node=client.get_best_node(info.endpoint) if is_new else None,
        )
        player.voice = self

        try:
            await player.connect_voice(info, info.channel_id or self.channel.id)
        except BaseException:
            if is_new:
                await self.disconnect()
            raise

    async def disconnect(self) -> None:
        """Destroy the player. Use :meth:`leave` to leave the channel."""
        guild_id = self.channel.guild_id
        if _client is None or guild_id is None or _client.player_manager.get(guild_id) is None:
            return
        try:
            await _client.player_manager.destroy(guild_id)
        except NODE_ERRORS as error:
            _log.debug("Could not remove the player of %d from its node: %r", guild_id, error)
