"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import Any

import rcrd

from PikiBot.API import PikiBundle

from ..core.modules import ModuleStore
from ..core.sync import GuildSync


class DashboardBundle(PikiBundle, name="Dashboard"):
    """Keeps the servers shown in the dashboard up to date."""

    def __init__(self, sync: GuildSync, modules: ModuleStore) -> None:
        self.sync = sync
        self.modules = modules

    @rcrd.listen("READY")
    async def on_ready(self, ready: rcrd.Ready) -> None:
        self.modules.publish()
        # It is a list with the ID of the shard and the number of shards, as Discord sends it.
        shard: Any = ready.shard or (0, 1)
        await self.sync.keep_only(
            {guild.id for guild in ready.guilds}, (int(shard[0]), int(shard[1]))
        )

    @rcrd.listen("GUILD_CREATE")
    async def on_guild_create(self, event: rcrd.GuildCreate) -> None:
        self.sync.queue(event.guild.id)

    @rcrd.listen("GUILD_UPDATE")
    async def on_guild_update(self, guild: rcrd.Guild) -> None:
        self.sync.queue(guild.id)

    @rcrd.listen("GUILD_DELETE")
    async def on_guild_delete(self, guild: rcrd.UnavailableGuild) -> None:
        # It is also sent when Discord has an outage, and the bot is still in the server.
        if not guild.unavailable:
            await self.sync.remove(guild.id)

    @rcrd.listen("CHANNEL_CREATE")
    async def on_channel_create(self, channel: rcrd.Channel) -> None:
        self._channel(channel)

    @rcrd.listen("CHANNEL_UPDATE")
    async def on_channel_update(self, channel: rcrd.Channel) -> None:
        self._channel(channel)

    @rcrd.listen("CHANNEL_DELETE")
    async def on_channel_delete(self, channel: rcrd.Channel) -> None:
        self._channel(channel)

    def _channel(self, channel: rcrd.Channel) -> None:
        if channel.guild_id is not None:
            self.sync.queue(channel.guild_id)

    @rcrd.listen("GUILD_ROLE_CREATE")
    async def on_role_create(self, event: rcrd.GuildRole) -> None:
        self.sync.queue(event.guild_id)

    @rcrd.listen("GUILD_ROLE_UPDATE")
    async def on_role_update(self, event: rcrd.GuildRole) -> None:
        self.sync.queue(event.guild_id)

    @rcrd.listen("GUILD_ROLE_DELETE")
    async def on_role_delete(self, event: rcrd.GuildRoleDelete) -> None:
        self.sync.queue(event.guild_id)

    @rcrd.listen("GUILD_MEMBER_UPDATE")
    async def on_member_update(self, member: rcrd.Member) -> None:
        # The roles of the bot decide which other ones it can give.
        user = self.sync.bot.user
        if user is not None and member.id == user.id and member.guild_id is not None:
            self.sync.queue(member.guild_id)
