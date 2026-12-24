"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from sqlalchemy import Select, delete, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import ProgrammingError

from PikiBot.API import Database

from .models import DisabledModule, ModuleInfo

if TYPE_CHECKING:
    from PikiBot.API import Bot

_log = logging.getLogger(__name__)
_DELAY = 2
_UNDEFINED_TABLE = "42P01"


class ModuleStore:
    """Where :attr:`PikiBot.switches` gets what each server turned off in the dashboard."""

    def __init__(self, bot: Bot) -> None:
        self.bot = bot
        self._changed = False
        self._warned = False
        self._task: asyncio.Task[None] | None = None

    async def disabled_modules(self, guild_id: int) -> frozenset[str]:
        return await self._read(
            select(DisabledModule.extension).where(DisabledModule.guild_id == guild_id)
        )

    async def disabled_guilds(self, module: str) -> frozenset[int]:
        return await self._read(
            select(DisabledModule.guild_id).where(DisabledModule.extension == module)
        )

    async def _read[T](self, query: Select[tuple[T]]) -> frozenset[T]:
        try:
            async with Database.acquire() as session:
                return frozenset(await session.scalars(query))
        except ProgrammingError as error:
            if getattr(error.orig, "sqlstate", None) != _UNDEFINED_TABLE:
                raise
            # Nobody could turn anything off yet, and the other modules have to keep working.
            if not self._warned:
                self._warned = True
                _log.warning(
                    "Servers cannot turn modules off until the database is updated"
                )
            return frozenset()

    def publish(self) -> None:
        """Save soon the list of modules for the dashboard. Several changes are saved at once."""
        # While the bot starts there is no database, and this is called again once it is ready.
        if not Database.is_initialized():
            return
        self._changed = True
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._publish())

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _publish(self) -> None:
        while self._changed:
            await asyncio.sleep(_DELAY)
            self._changed = False
            try:
                await self._save()
            except Exception:
                _log.exception("Could not save the list of modules for the dashboard")

    async def _save(self) -> None:
        rows = [
            {
                "extension": extension.key[:100],
                "name": extension.info.name[:100],
                "description": extension.info.description or "",
            }
            for extension in self.bot.extensions
            if not extension.info.always_enabled
        ]
        async with Database.acquire() as session:
            # What the servers turned off is kept, in case the extension is back.
            await session.execute(
                delete(ModuleInfo).where(
                    ModuleInfo.extension.not_in([row["extension"] for row in rows])
                )
            )
            if not rows:
                return
            statement = insert(ModuleInfo).values(rows)
            new = statement.excluded
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=[ModuleInfo.extension],
                    set_={"name": new.name, "description": new.description},
                    where=or_(
                        ModuleInfo.name.is_distinct_from(new.name),
                        ModuleInfo.description.is_distinct_from(new.description),
                    ),
                )
            )
