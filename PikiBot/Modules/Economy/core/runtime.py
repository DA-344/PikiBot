"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import discord
from discord.ext import tasks
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from PikiBot.API import Database

from ..domain import catalog
from ..domain.countries import CountryInfo, load_country
from .cycles import process_pending_cycles
from .errors import EconomyError, PermissionDenied
from .models import Country
from .rules import Rules
from .rules_store import load_rules, seed_rules
from .settings import EconomySettings

if TYPE_CHECKING:
    from PikiBot.API import Bot, Context

_log = logging.getLogger(__name__)

__all__ = ("Economy",)


class Economy:
    """Module service, created by ``setup`` and injected into cogs; it adds nothing to the bot object.

    Uses the PikiBot database (``Database``). Each server is a country and **every row belongs to a country**:
    queries never mix data from different servers, except for public ranking indicators and offers marked for export,
    which enable cross-server trade.
    """

    def __init__(self, bot: Bot, settings: EconomySettings) -> None:
        self.bot = bot
        self.settings = settings
        self._bootstrap_task: asyncio.Task[None] | None = None
        self._ticker = tasks.loop(seconds=settings.tick_seconds)(self._tick)

    # -- lifecycle
    def start(self) -> None:
        self._bootstrap_task = asyncio.create_task(self._bootstrap())

    async def _bootstrap(self) -> None:
        """The database connects after modules load; wait until it is ready, then seed the goods catalog."""
        for _ in range(240):
            if Database.is_initialized():
                break
            await asyncio.sleep(0.5)
        else:
            _log.error("Economy: database was not initialized; the module will remain inactive")
            return
        async with Database.acquire() as session:
            await catalog.seed_catalog(session)  # Add only missing catalog entries and decree definitions.
            await seed_rules(session)
        self._ticker.start()

    async def stop(self) -> None:
        if self._bootstrap_task:
            self._bootstrap_task.cancel()
        self._ticker.cancel()

    async def _tick(self) -> None:
        async with Database.acquire() as session:
            country_ids = list((await session.execute(select(Country.id))).scalars())
        for cid in country_ids:  # Process one country (server) at a time, in its own transaction.
            try:
                async with Database.acquire() as session:
                    info = await load_country(session, country_id=cid)
                    await process_pending_cycles(session, self.settings, info)
            except Exception:
                _log.exception("Economy[country %s]: cycle failed; it will be retried", cid)

    # -- command utilities
    @asynccontextmanager
    async def session(self, ctx: Context | discord.Interaction) -> AsyncIterator[AsyncSession]:
        if ctx.guild is None:
            raise EconomyError("This command can only be used in a server.")
        if not Database.is_initialized():
            raise EconomyError("The database is not available yet. Try again in a few seconds.")
        async with Database.acquire() as s:
            yield s

    async def country(self, session: AsyncSession, ctx: Context | discord.Interaction) -> CountryInfo:
        """The country for *this* server, the only one whose private data a command may read or write."""
        assert ctx.guild is not None
        return await load_country(session, guild_id=ctx.guild.id)

    async def rules(self, session: AsyncSession, info: CountryInfo) -> Rules:
        return await load_rules(session, info.id)

    @staticmethod
    def key(ctx: Context, prefix: str) -> str:
        """Idempotency key tied to the interaction or message so retries do not duplicate a payment."""
        ident = ctx.interaction.id if ctx.interaction is not None else ctx.message.id
        return f"{prefix}:{ident}"

    @staticmethod
    def is_admin(ctx: Context) -> bool:
        perms = getattr(ctx.author, "guild_permissions", None)
        return bool(perms and perms.manage_guild)

    async def require_admin(self, ctx: Context) -> None:
        """Discord administration permission; it does not grant policy authority or ownership."""
        if not self.is_admin(ctx) and not await self.bot.is_owner(ctx.author):
            raise PermissionDenied("You need the Manage Server permission.")

    async def require_owner(self, ctx: Context) -> None:
        if not await self.bot.is_owner(ctx.author):
            raise PermissionDenied("Only the bot owner can do this.")
