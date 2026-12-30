"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""
from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Any

import rcrd

from PikiBot.API import ignores_switch

if TYPE_CHECKING:
    from PikiBot.API import Bot, PikiBundle

    from .core.panels import Panels
    from .core.polls import Polls
    from .core.remote import Remote
    from .core.sessions import PlayerSessions
    from .core.store import Settings

_log = logging.getLogger(__name__)

_sessions: PlayerSessions | None = None
_panels: Panels | None = None
_polls: Polls | None = None
_remote: Remote | None = None
_settings: Settings | None = None
_bundles: list[PikiBundle] = []


def get_env_vars() -> list[dict[str, Any]]:
    return [
        {
            "host": os.environ[f"LAVALINK_NODE_{node}_SERVER_HOST"],
            "port": int(os.environ[f"LAVALINK_NODE_{node}_SERVER_PORT"]),
            "password": os.environ[f"LAVALINK_NODE_{node}_SERVER_PASSWORD"],
            # These can be empty, like in .env.example.
            "region": os.environ.get(f"LAVALINK_NODE_{node}_SERVER_REGION") or "us",
            "name": os.environ.get(f"LAVALINK_NODE_{node}_SERVER_NAME") or f"default-node-{node}",
            "ssl": os.environ.get(f"LAVALINK_NODE_{node}_SERVER_SSL", "false").lower() == "true",
        }
        for node in range(1, int(os.environ.get("LAVALINK_NODE_COUNT") or 1) + 1)
    ]


@rcrd.listen("VOICE_STATE_UPDATE")
@ignores_switch
async def on_voice_state_update(state: rcrd.VoiceState) -> None:
    """Notice when everybody leaves the channel, or somebody comes back."""
    from .wrapper import get_client

    if state.guild_id is None:
        return
    if (player := get_client().player_manager.get(state.guild_id)) is not None:
        await player.check_inactivity()
        if _polls is not None:
            await _polls.recheck(state.guild_id)
        if _remote is not None:
            _remote.publish(state.guild_id)


async def setup(bot: Bot) -> None:
    global _panels, _polls, _remote, _sessions, _settings
    from .bundles.panel import PanelBundle
    from .bundles.playback import PlaybackBundle
    from .bundles.queue import QueueBundle
    from .bundles.settings import SettingsBundle
    from .core import icons
    from .core.panels import Panels
    from .core.polls import Polls
    from .core.remote import Remote
    from .core.service import Music
    from .core.sessions import PlayerSessions
    from .core.store import Settings
    from .wrapper import LavalinkClient, set_client

    if not bot.user:
        raise RuntimeError("Bot user is not available. Ensure the bot is logged in before loading the music extension.")

    try:
        nodes_params = get_env_vars()
    except (KeyError, ValueError) as error:
        _log.error("Missing or invalid Lavalink environment variables (%s). See .env.example.", error)
        return

    client = LavalinkClient(bot)
    for node_params in nodes_params:
        client.add_node(**node_params)

    set_client(client)
    bot.add(on_voice_state_update)
    await icons.load(bot)
    _settings = Settings()
    _panels = Panels(bot, client, _settings)
    _polls = Polls(bot, client, _settings)
    shared = Music(bot, client), _panels, _polls
    playback, queue, settings = (
        PlaybackBundle(*shared),
        QueueBundle(*shared),
        SettingsBundle(*shared),
    )
    playback.music_group.include(queue, settings)
    for bundle in (playback, queue, settings, PanelBundle(*shared)):
        bot.add(bundle)
        _bundles.append(bundle)
    _sessions = PlayerSessions(bot, client)
    _sessions.start()
    _remote = Remote(bot, client, *shared)
    _remote.start()
    _log.info("Loaded music extension")


async def teardown(bot: Bot) -> None:
    global _panels, _polls, _remote, _sessions, _settings
    from .wrapper import NotConnected, VoiceClient, get_client, set_client

    try:
        client = get_client()
    except NotConnected:
        return

    while _bundles:
        bot.remove(_bundles.pop())
    bot.remove(on_voice_state_update)
    if _remote is not None:
        await _remote.stop()
        _remote = None
    if _panels is not None:
        await _panels.stop()
        _panels = None
    if _polls is not None:
        _polls.stop()
        _polls = None
    if _settings is not None:
        await _settings.close()
        _settings = None
    if _sessions is not None:
        # Leaving the channels forgets the players, so they are stored before.
        await _sessions.stop()
        _sessions = None
    for voice in bot.voice_connections:
        if isinstance(voice, VoiceClient):
            try:
                await voice.leave()
            except Exception:
                _log.exception("Could not leave a voice channel")
    await client.close()
    set_client(None)
    _log.info("Unloaded music extension")
