"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import rcrd
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from PikiBot.API import Database

from ..domain import catalog
from ..domain.countries import CountryInfo, load_country
from .cycles import process_pending_cycles
from .errors import EconomyError, PermissionDenied
from .i18n import tr
from .models import Country
from .rules import Rules
from .rules_store import load_rules, seed_rules
from .settings import EconomySettings

if TYPE_CHECKING:
    from PikiBot.API import Bot, Context

_log = logging.getLogger(__name__)

__all__ = ("Economy",)


class Economy:
    """Module service, created by ``setup`` and injected into bundles; it adds nothing to the bot object.

    Uses the PikiBot database (``Database``). Each server is a country and **every row belongs to a country**:
    queries never mix data from different servers, except for public ranking indicators and offers marked for export,
    which enable cross-server trade.
    """

    def __init__(self, bot: Bot, settings: EconomySettings) -> None:
        self.bot = bot
        self.settings = settings
        self._bootstrap_task: asyncio.Task[None] | None = None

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
            _log.error(
                "Economy: database was not initialized; the module will remain inactive"
            )
            return
        async with Database.acquire() as session:
            await catalog.seed_catalog(
                session
            )  # Add only missing catalog entries and decree definitions.
            await seed_rules(session)
        while True:
            try:
                await self._tick()
            except Exception:
                _log.exception("Economy tick failed")
            await asyncio.sleep(self.settings.tick_seconds)

    async def stop(self) -> None:
        if self._bootstrap_task:
            self._bootstrap_task.cancel()
            await asyncio.gather(self._bootstrap_task, return_exceptions=True)
            self._bootstrap_task = None

    async def _tick(self) -> None:
        off = await self.bot.switches.disabled_guilds(__name__)
        async with Database.acquire() as session:
            rows = await session.execute(select(Country.id, Country.guild_id))
            country_ids = [cid for cid, guild_id in rows if guild_id not in off]
        for cid in (
            country_ids
        ):  # Process one country (server) at a time, in its own transaction.
            try:
                async with Database.acquire() as session:
                    info = await load_country(session, country_id=cid)
                    await process_pending_cycles(session, self.settings, info)
            except Exception:
                _log.exception(
                    "Economy[country %s]: cycle failed; it will be retried", cid
                )

    # -- command utilities
    @asynccontextmanager
    async def session(
        self, ctx: Context | rcrd.Interaction
    ) -> AsyncGenerator[AsyncSession]:
        if ctx.guild_id is None:
            raise EconomyError(tr("This command can only be used in a server."))
        if not Database.is_initialized():
            raise EconomyError(
                tr("The database is not available yet. Try again in a few seconds.")
            )
        async with Database.acquire() as s:
            yield s

    async def country(
        self, session: AsyncSession, ctx: Context | rcrd.Interaction
    ) -> CountryInfo:
        """The country for *this* server, the only one whose private data a command may read or write."""
        assert ctx.guild_id is not None
        return await load_country(session, guild_id=ctx.guild_id)

    async def rules(self, session: AsyncSession, info: CountryInfo) -> Rules:
        return await load_rules(session, info.id)

    @staticmethod
    def key(ctx: Context | rcrd.Interaction, prefix: str) -> str:
        """Idempotency key tied to the interaction or message so retries do not duplicate a payment."""
        source = (
            ctx if isinstance(ctx, rcrd.Interaction) else ctx.interaction or ctx.message
        )
        if source is None:
            raise RuntimeError("The invocation has no interaction or message")
        return f"{prefix}:{source.id}"

    @staticmethod
    async def is_admin(ctx: Context | rcrd.Interaction) -> bool:
        if ctx.member is None:
            return False
        perms = ctx.member.permissions
        if perms is None:
            perms = await ctx.member.fetch_permissions()
        return bool(
            perms & (rcrd.Permissions.ADMINISTRATOR | rcrd.Permissions.MANAGE_GUILD)
        )

    async def can_administer(self, ctx: Context | rcrd.Interaction) -> bool:
        """Whether the user has the Discord permission to administer the economy, or owns the bot."""
        if await self.is_admin(ctx):
            return True
        return ctx.author is not None and await self.bot.is_owner(ctx.author)

    async def require_admin(self, ctx: Context | rcrd.Interaction) -> None:
        """Discord administration permission; it does not grant policy authority or ownership."""
        if not await self.can_administer(ctx):
            raise PermissionDenied(tr("You need the Manage Server permission."))

    async def require_owner(self, ctx: Context) -> None:
        if not await self.bot.is_owner(ctx.author):
            raise PermissionDenied(tr("Only the bot owner can do this."))
