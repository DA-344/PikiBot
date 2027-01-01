"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

import msgspec
from sqlalchemy.dialects.postgresql import insert

from PikiBot.API import Database, DatabaseEvent, GuildCache

from .errors import Problem
from .i18n import tr
from .models import MusicGuild
from .options import MAX_ROLES, GuildOptions, PanelOptions, is_rule, load_panel

_log = logging.getLogger(__name__)
TOPIC = "music"


async def load(guild_id: int) -> GuildOptions:
    """Read the settings of a server."""
    async with Database.acquire() as session:
        row: Any = await session.get(MusicGuild, guild_id)
        if row is None:
            return GuildOptions()
        default = GuildOptions()
        return GuildOptions(
            dj_roles=frozenset(row.dj_roles),
            skip_votes=row.skip_votes if is_rule(row.skip_votes) else default.skip_votes,
            previous_votes=(
                row.previous_votes if is_rule(row.previous_votes) else default.previous_votes
            ),
            panel=load_panel(row.panel),
        )


class Settings:
    """The settings of the servers, which are kept in memory until they change."""

    def __init__(self) -> None:
        self._cache: GuildCache[GuildOptions] = GuildCache(TOPIC, load)
        self._unsubscribe: list[Callable[[], None]] = []

    def on_change(self, callback: Callable[[DatabaseEvent], None]) -> None:
        """Call a function when they change, also from the dashboard."""
        self._unsubscribe.append(Database.events.subscribe(TOPIC, callback))

    async def get(self, guild_id: int) -> GuildOptions:
        """Get the settings of a server. Music works without the database, with the default ones."""
        if not Database.is_initialized():
            return GuildOptions()
        try:
            return await self._cache.get(guild_id)
        except Exception:
            _log.exception("Could not read the music settings of %d", guild_id)
            return GuildOptions()

    async def save(self, guild_id: int, **changes: Any) -> GuildOptions:
        """Change some settings of a server."""
        if not Database.is_initialized():
            raise Problem(tr("The database is not available, so the settings cannot be changed."))
        if len(changes.get("dj_roles", ())) > MAX_ROLES:
            raise Problem(tr("There can be up to {n} DJ roles.", n=MAX_ROLES))
        for name in ("skip_votes", "previous_votes"):
            if name in changes and not is_rule(changes[name]):
                raise Problem(tr("That number of votes is not valid."))
        if isinstance(panel := changes.get("panel"), PanelOptions):
            changes["panel"] = msgspec.to_builtins(panel)
        async with Database.acquire() as session:
            await session.execute(
                insert(MusicGuild)
                .values(guild_id=guild_id, **changes)
                .on_conflict_do_update(index_elements=["guild_id"], set_=changes)
            )
        self._cache.invalidate(guild_id)
        return await self.get(guild_id)

    async def close(self) -> None:
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        await self._cache.close()
