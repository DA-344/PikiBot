"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from time import time
from typing import TYPE_CHECKING, Any

import msgspec
import rcrd
from rcrd import commands
from rcrd.commands import Choice

from PikiBot.API import Context, PikiBundle

from ..core.enums import AccountKind
from ..core.errors import EconomyError, InvalidInput
from ..core.runtime import Economy
from ..domain import catalog, companies, countries

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from PikiBot.API import Bot

    from ..domain.countries import CountryInfo

_log = logging.getLogger(__name__)

__all__ = ("EcoBundle", "parse_json", "reply")


COMPONENTS_V2 = rcrd.MessageFlags.IS_COMPONENTS_V2
ACCENT_COLOR = 0x11806A


def economy_card(text: str) -> list[rcrd.Container]:
    """Build a framed Components V2 card containing a text display."""
    return [
        rcrd.Container(
            [
                rcrd.TextDisplay("## 💠 Economy"),
                rcrd.Separator(),
                rcrd.TextDisplay(text[:3750]),
            ],
            accent_color=ACCENT_COLOR,
        )
    ]


async def component_state(interaction: rcrd.Interaction, denied: str) -> dict | None:
    data = await interaction.get_cached_data()
    if data is None or data["expires"] < time():
        await interaction.respond(
            "This card expired. Open it again with the original command.",
            ephemeral=True,
        )
        return None
    if interaction.author is None or interaction.author.id != data["user_id"]:
        await interaction.respond(denied, ephemeral=True)
        return None
    return data


def navigation_row(prefix: str, data: dict, index: int, last: int) -> rcrd.ActionRow:
    return rcrd.ActionRow(
        [
            rcrd.Button(
                custom_id=f"{prefix}:previous",
                label="Previous",
                emoji="◀️",
                style=rcrd.ButtonStyle.SECONDARY,
                disabled=index == 0,
                cache_data=data,
            ),
            rcrd.Button(
                custom_id=f"{prefix}:next",
                label="Next",
                emoji="▶️",
                style=rcrd.ButtonStyle.PRIMARY,
                disabled=index == last,
                cache_data=data,
            ),
            rcrd.Button(
                custom_id=f"{prefix}:close",
                label="Close",
                emoji="✖️",
                style=rcrd.ButtonStyle.SECONDARY,
                cache_data=data,
            ),
        ]
    )


async def reply(ctx: Context, text: str, **kwargs: Any) -> None:
    button = rcrd.Button(
        label="Economy Guide",
        emoji="📖",
        style=rcrd.ButtonStyle.SECONDARY,
        custom_id="economy:open-guide",
        cache_data={"user_id": ctx.author.id, "expires": time() + 300},
    )
    await ctx.respond(
        components=[*economy_card(text), rcrd.ActionRow([button])],
        flags=COMPONENTS_V2,
        **kwargs,
    )


def matching_choices(current: str, entries: Iterable[tuple[str, str]]) -> list[Choice]:
    query = current.casefold()
    return [
        Choice(name=label[:100], value=value)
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


class EcoBundle(PikiBundle):
    """Base class for bundles, providing access to ``Economy`` and consistent business-error handling."""

    def __init__(self, bot: Bot, economy: Economy) -> None:
        self.bot = bot
        self._eco = economy  # Injected through the constructor; no attributes are added to the bot.

    @property
    def eco(self) -> Economy:
        return self._eco

    @rcrd.error_handler
    async def bundle_command_error(self, ctx: Context, error: Exception) -> None:
        if isinstance(error, commands.UsageError):
            await ctx.respond(str(error), ephemeral=True)
            return
        if isinstance(error, EconomyError):
            await reply(ctx, f"❌ {error}", ephemeral=True)
            return
        _log.error("Unexpected error in %s", ctx.command, exc_info=error)
        await reply(
            ctx, "❌ Internal economy error. It has been logged.", ephemeral=True
        )

    async def sector_choices(
        self,
        interaction: rcrd.Interaction,
        current: str,
        *,
        unlocked_only: bool = True,
    ) -> list[Choice]:
        if interaction.guild_id is None:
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
            Choice(name=f"{sector.name} ({key})"[:100], value=key)
            for key, sector in sectors.items()
            if (not unlocked_only or key in unlocked)
            and (query in key.casefold() or query in sector.name.casefold())
            and (
                unlocked_only
                or (key not in unlocked and set(sector.requires) <= unlocked)
            )
        ][:25]

    async def catalog_choices(
        self,
        interaction: rcrd.Interaction,
        current: str,
        catalog_name: str,
    ) -> list[Choice]:
        if interaction.guild_id is None:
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
        return matching_choices(
            current, ((f"{value.name} ({key})", key) for key, value in values.items())
        )

    async def rule_choices(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        if interaction.guild_id is None:
            return []
        try:
            async with self.eco.session(interaction) as s:
                info = await self.eco.country(s, interaction)
                rules = await self.eco.rules(s, info)
        except EconomyError:
            return []
        return matching_choices(
            current,
            ((f"{key}: {spec.description}", key) for key, spec in rules.specs.items()),
        )

    async def company_choices(
        self,
        interaction: rcrd.Interaction,
        current: int,
        *,
        include_personal: bool = False,
    ) -> list[Choice]:
        if interaction.guild_id is None:
            return []
        try:
            async with self.eco.session(interaction) as s:
                info = await self.eco.country(s, interaction)
                entries = await companies.list_companies(s, info)
        except EconomyError:
            return []

        query = str(current or "")
        choices = [
            Choice(name=f"{name} (#{company_id})"[:100], value=company_id)
            for company_id, name, *_ in entries
            if not current
            or query in str(company_id)
            or query.casefold() in name.casefold()
        ]
        if include_personal and (not current or "personal" in query.casefold()):
            choices.insert(0, Choice(name="Personal inventory (#0)", value=0))
        return choices[:25]

    async def actor(
        self, s: AsyncSession, info: CountryInfo, ctx: Context
    ) -> tuple[int, int]:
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
