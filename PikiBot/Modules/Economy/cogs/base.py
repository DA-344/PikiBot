"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

import discord
import msgspec
from discord import app_commands
from discord.ext import commands

from PikiBot.API import Context, PikiCog

from ..core.enums import AccountKind
from ..core.errors import EconomyError, InvalidInput
from ..core.runtime import Economy
from ..domain import catalog, companies, countries

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from PikiBot.API import Bot

    from ..domain.countries import CountryInfo

_log = logging.getLogger(__name__)

__all__ = ("EcoCog", "parse_json", "reply")


def _card_container(text: str) -> discord.ui.Container[Any]:
    container = discord.ui.Container(accent_color=discord.Color.dark_teal())
    container.add_item(discord.ui.TextDisplay("## 💠 Economy"))
    container.add_item(discord.ui.Separator())
    container.add_item(discord.ui.TextDisplay(text[:3750]))
    return container


def text_view(text: str, *, timeout: float | None = None) -> discord.ui.LayoutView:
    """Build a framed Components V2 card containing a text display."""
    view = discord.ui.LayoutView(timeout=timeout)
    container = _card_container(text)
    view.add_item(container)
    return view


class _EconomyGuideRow(discord.ui.ActionRow):
    @discord.ui.button(label="Economy Guide", emoji="📖", style=discord.ButtonStyle.secondary)
    async def open_guide(self, interaction: discord.Interaction, button: discord.ui.Button["_EconomyGuideRow"]) -> None:
        from .guide import EconomyGuideView

        await interaction.response.send_message(view=EconomyGuideView(interaction.user.id), ephemeral=True)


class _EconomyCard(discord.ui.LayoutView):
    def __init__(self, text: str, user_id: int) -> None:
        super().__init__(timeout=300)
        self.user_id = user_id
        self.add_item(_card_container(text))
        self.add_item(_EconomyGuideRow())

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message("Use `/eco guide` to open your own guide.", ephemeral=True)
            return False
        return True

async def reply(ctx: Context, text: str, **kwargs: Any) -> None:
    await ctx.send(view=_EconomyCard(text, ctx.author.id), **kwargs)


def matching_choices(current: str, entries: Iterable[tuple[str, str]]) -> list[app_commands.Choice[str]]:
    query = current.casefold()
    return [
        app_commands.Choice(name=label[:100], value=value)
        for label, value in entries
        if query in label.casefold() or query in value.casefold()
    ][:25]


def parse_json(text: str) -> Any:
    """Decode a JSON object (optionally inside a Markdown code fence) using ``msgspec``."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        return msgspec.json.decode(cleaned, type=dict[str, Any])
    except (msgspec.DecodeError, msgspec.ValidationError) as exc:
        raise InvalidInput(f"Invalid JSON: {exc}") from None


class EcoCog(PikiCog):
    """Base class for cogs, providing access to ``Economy`` and consistent business-error handling."""

    def __init__(self, bot: Bot, economy: Economy) -> None:
        self.bot = bot
        self._eco = economy  # Injected through the constructor; no attributes are added to the bot.

    @property
    def eco(self) -> Economy:
        return self._eco

    async def cog_command_error(self, ctx: Context, error: Exception) -> None:  # type: ignore[override]
        original: BaseException = error
        while getattr(original, "original", None) is not None:
            original = original.original  # type: ignore[attr-defined]
        if isinstance(original, commands.CommandOnCooldown):
            minutes = max(1, int(original.retry_after // 60) + 1)
            await reply(ctx, f"Your last shift is still in progress. Try again in about {minutes} minute(s).", ephemeral=True)
            return
        if isinstance(original, EconomyError):
            await reply(ctx, f"❌ {original}", ephemeral=True)
            return
        _log.error("Unexpected error in %s", ctx.command, exc_info=original)
        await reply(ctx, "❌ Internal economy error. It has been logged.", ephemeral=True)

    async def sector_choices(
        self,
        interaction: discord.Interaction,
        current: str,
        *,
        unlocked_only: bool = True,
    ) -> list[app_commands.Choice[str]]:
        if interaction.guild is None:
            return []
        try:
            async with self.eco.session(interaction) as s:
                info = await self.eco.country(s, interaction)
                sectors = await catalog.get_sectors(s)
                unlocked = await countries.unlocked_sectors(s, info.id)
        except EconomyError:
            return []

        query = current.casefold()
        return [
            app_commands.Choice(name=f"{sector.name} ({key})"[:100], value=key)
            for key, sector in sectors.items()
            if (not unlocked_only or key in unlocked)
            and (query in key.casefold() or query in sector.name.casefold())
            and (unlocked_only or (key not in unlocked and set(sector.requires) <= unlocked))
        ][:25]

    async def catalog_choices(
        self,
        interaction: discord.Interaction,
        current: str,
        catalog_name: str,
    ) -> list[app_commands.Choice[str]]:
        if interaction.guild is None:
            return []
        try:
            async with self.eco.session(interaction) as s:
                entries = {
                    "goods": catalog.get_goods,
                    "recipes": catalog.get_recipes,
                    "projects": catalog.get_projects,
                }[catalog_name]
                values = await entries(s)
        except EconomyError:
            return []
        return matching_choices(current, ((f"{value.name} ({key})", key) for key, value in values.items()))

    async def rule_choices(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        if interaction.guild is None:
            return []
        try:
            async with self.eco.session(interaction) as s:
                info = await self.eco.country(s, interaction)
                rules = await self.eco.rules(s, info)
        except EconomyError:
            return []
        return matching_choices(current, ((f"{key}: {spec.description}", key) for key, spec in rules.specs.items()))

    async def company_choices(
        self,
        interaction: discord.Interaction,
        current: int,
        *,
        include_personal: bool = False,
    ) -> list[app_commands.Choice[int]]:
        if interaction.guild is None:
            return []
        try:
            async with self.eco.session(interaction) as s:
                info = await self.eco.country(s, interaction)
                entries = await companies.list_companies(s, info)
        except EconomyError:
            return []

        query = str(current)
        choices = [
            app_commands.Choice(name=f"{name} (#{company_id})"[:100], value=company_id)
            for company_id, name, *_ in entries
            if current == 0 or query in str(company_id) or query.casefold() in name.casefold()
        ]
        if include_personal and (current == 0 or "personal" in query.casefold()):
            choices.insert(0, app_commands.Choice(name="Personal inventory (#0)", value=0))
        return choices[:25]

    async def actor(self, s: AsyncSession, info: CountryInfo, ctx: Context) -> tuple[int, int]:
        return await countries.get_citizen(s, info, ctx.author.id)

    async def acting_party(
        self, s: AsyncSession, info: CountryInfo, ctx: Context, company_id: int
    ) -> tuple[AccountKind, int, int, str]:
        """Resolve the acting party: the citizen (``company_id=0``) or a company the user can manage.

        Returns ``(kind, id, account_id, label)``.
        """
        cid, acc = await self.actor(s, info, ctx)
        if not company_id:
            return AccountKind.CITIZEN, cid, acc, "you"
        company = await companies.get_company(s, info, company_id)
        companies.assert_can_manage(info, company, cid, ctx.author.id)
        return AccountKind.COMPANY, company.id, company.account_id, company.name
