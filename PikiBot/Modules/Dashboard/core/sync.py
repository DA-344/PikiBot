"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

import rcrd
from sqlalchemy import delete, or_
from sqlalchemy.dialects.postgresql import insert

from PikiBot.API import ELEVATED_PERMISSIONS, Database

from .models import DashboardGuild

if TYPE_CHECKING:
    from PikiBot.API import Bot

_log = logging.getLogger(__name__)
_DELAY = 2
_CHANNEL_TYPES = frozenset(
    {
        rcrd.ChannelType.GUILD_TEXT,
        rcrd.ChannelType.GUILD_VOICE,
        rcrd.ChannelType.GUILD_CATEGORY,
        rcrd.ChannelType.GUILD_ANNOUNCEMENT,
        rcrd.ChannelType.GUILD_STAGE_VOICE,
        rcrd.ChannelType.GUILD_FORUM,
        rcrd.ChannelType.GUILD_MEDIA,
    }
)


class GuildSync:
    """Copies the servers in the cache of the bot to the database."""

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self._pending: set[int] = set()
        self._task: asyncio.Task[None] | None = None

    def queue(self, guild_id: int) -> None:
        """Save a server soon. Several changes in a row are saved at once."""
        self._pending.add(guild_id)
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._flush())

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _flush(self) -> None:
        while self._pending:
            await asyncio.sleep(_DELAY)
            guild_ids, self._pending = self._pending, set()
            for guild_id in guild_ids:
                try:
                    await self._save(guild_id)
                except Exception:
                    _log.exception(
                        "Could not save guild %s for the dashboard", guild_id
                    )

    async def _save(self, guild_id: int) -> None:
        cache: Any = self.bot.cache
        guild = cache.guild(guild_id)
        if guild is None or not Database.is_initialized():
            return
        values = {
            "name": guild.name,
            "icon": guild.icon.key if guild.icon is not None else None,
            "channels": [
                {
                    "id": str(channel.id),
                    "name": channel.name or "",
                    "type": int(channel.kind),
                    "position": channel.position or 0,
                    "parent_id": str(channel.parent_id) if channel.parent_id else None,
                }
                for channel in sorted(cache.guild_channels(guild_id), key=_by_id)
                if channel.kind in _CHANNEL_TYPES
            ],
            "roles": self._roles(guild),
        }
        statement = insert(DashboardGuild).values(id=guild_id, **values)
        async with Database.acquire() as session:
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=[DashboardGuild.id],
                    set_=values,
                    # Every server is received again on each start, so only announce real changes.
                    where=or_(
                        *(
                            getattr(DashboardGuild, name).is_distinct_from(
                                statement.excluded[name]
                            )
                            for name in values
                        )
                    ),
                )
            )

    def _roles(self, guild: rcrd.Guild) -> list[dict[str, Any]]:
        cache: Any = self.bot.cache
        user = self.bot.user
        me = cache.member(guild.id, user.id) if user is not None else None
        own = set(me.roles) if me is not None else set()
        top = max((role.position for role in guild.roles if role.id in own), default=0)
        return [
            {
                "id": str(role.id),
                "name": role.name,
                "color": role.color,
                "position": role.position,
                "mentionable": role.mentionable,
                "giveable": not role.managed
                and role.position < top
                and not role.permissions & ELEVATED_PERMISSIONS,
            }
            for role in sorted(guild.roles, key=_by_id)
            if role.id != guild.id  # everyone
        ]

    async def remove(self, guild_id: int) -> None:
        self._pending.discard(guild_id)
        async with Database.acquire() as session:
            await session.execute(
                delete(DashboardGuild).where(DashboardGuild.id == guild_id)
            )

    async def keep_only(self, guild_ids: set[int], shard: tuple[int, int]) -> None:
        """Remove the servers of a shard that the bot left while it was offline."""
        shard_id, shard_count = shard
        async with Database.acquire() as session:
            await session.execute(
                delete(DashboardGuild).where(
                    DashboardGuild.id.not_in(guild_ids),
                    DashboardGuild.id // 2**22 % shard_count == shard_id,
                )
            )


def _by_id[T: (rcrd.Channel, rcrd.Role)](item: T) -> int:
    return item.id
