"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import msgspec
import rcrd
from rcrd.commands import Choice
from sqlalchemy import select

from PikiBot.API import Context, group

from ..core.enums import GovernmentType
from ..core.errors import InvalidInput
from ..core.ledger import Ledger
from ..core.models import FraudFlag
from ..domain import bank, countries, government, politics, stats
from .base import EcoBundle, matching_choices, private, reply
from .panels import open_page


class AdminBundle(EcoBundle, name="Economy administration"):
    """Commands to found the country and to look after its economy, for administrators."""

    @group("admin", "Found the country and look after its economy")
    @private
    async def admin(self, ctx: Context) -> None:
        await open_page(self.eco, ctx, "country")

    @admin.duet(name="found", description="Set up the economy of this server")
    async def found(
        self,
        ctx: Context,
        name: str,
        code: str,
        symbol: str,
        decimals: int = 2,
        cycle_hours: int = 24,
        currency_name: str | None = None,
    ) -> None:
        """Found the country: set its name, currency code (e.g. PKB), symbol, decimal places, and immutable cycle length in hours."""
        await self.eco.require_admin(ctx)
        if ctx.guild_id is None:
            raise InvalidInput("This command can only be used in a server.")
        code = code.upper()
        async with self.eco.session(ctx) as s:
            info = await countries.found_country(
                s,
                self.eco.settings,
                guild_id=ctx.guild_id,
                name=name,
                code=code,
                symbol=symbol,
                decimals=decimals,
                currency_name=currency_name or code,
                cycle_hours=cycle_hours,
            )
            msg = (
                f"✅ **{info.name}** is ready with {info.code} ({info.symbol}) and a {cycle_hours}-hour cycle.\n"
                f"The treasury starts with {info.fmt(self.eco.settings.starting_treasury_major * 10**info.decimals)}. "
                "Open the menu to join and to choose a leader."
            )
        await reply(ctx, msg)

    @admin.duet(
        name="leader",
        description="Appoint the leader of the country, or nobody",
    )
    async def leader(self, ctx: Context, *, member: rcrd.Member | None = None) -> None:
        await self.eco.require_admin(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            await government.set_representative(s, info, member.id if member else None)
        await reply(ctx, f"✅ Leader: {member.mention if member else 'nobody'}")

    @admin.duet(
        name="government",
        description="Choose how the leader is chosen: appointed or elected",
    )
    async def government_type(self, ctx: Context, *, gtype: str) -> None:
        await self.eco.require_admin(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            await politics.set_government_type(
                s, info, await self.eco.rules(s, info), gtype
            )
        await reply(ctx, f"✅ Government system: **{gtype}**.")

    @government_type.autocomplete("gtype")
    async def government_type_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return matching_choices(
            current,
            (
                (value.title(), value)
                for value in (
                    GovernmentType.APPOINTED.value,
                    GovernmentType.ELECTED.value,
                )
            ),
        )

    @admin.duet(
        name="mint",
        description="Issue money to the treasury, up to a limit per day",
    )
    async def mint(self, ctx: Context, amount: str, reason: str = "issuance") -> None:
        await self.eco.require_admin(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            value = info.parse(amount)
            await countries.mint(
                s,
                self.eco.settings,
                info,
                amount=value,
                actor_id=ctx.author.id,
                reason=reason,
                unlimited=await self.bot.is_owner(ctx.author),
                key=self.eco.key(ctx, "mint"),
            )
            msg = f"🏦 Issued {info.fmt(value)} to the treasury. Reason: {reason}"
        await reply(ctx, msg)

    @admin.duet(
        name="capitalize",
        description="Add reserves to the bank in the currency of the country (bot owner)",
    )
    async def capitalize(self, ctx: Context, amount: str) -> None:
        await self.eco.require_owner(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            value = info.parse(amount)
            await bank.capitalize(
                s, info, value, ctx.author.id, self.eco.key(ctx, "cap")
            )
        await reply(
            ctx,
            f"🏦 Bank reserves capitalized by {info.fmt(value)} (issuance recorded in the ledger).",
        )

    @admin.duet(name="audit", description="Check that the balances match the ledger")
    async def audit(self, ctx: Context) -> None:
        await self.eco.require_admin(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            problems = await Ledger.reconcile(s, info.currency_id)
        await reply(
            ctx,
            "✅ Ledger is balanced."
            if not problems
            else "⚠️ Discrepancies:\n" + "\n".join(problems[:15]),
        )

    @admin.duet(
        name="diagnostics",
        description="Wealth inequality, concentration, and money velocity",
    )
    async def diagnostics(self, ctx: Context) -> None:
        await self.eco.require_admin(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            d = await stats.diagnostics(s, info)
        await reply(
            ctx,
            f"🩺 Citizens: {d['citizens']} · Gini: {d['gini']} · Top 10% own {d['top10_share'] * 100:.1f}% · money velocity: {d['money_velocity']} · supply: {info.fmt(d['supply'])}",
        )

    @admin.duet(name="flags", description="Unreviewed flags for possible abuse")
    async def flags(self, ctx: Context, limit: int = 10) -> None:
        await self.eco.require_admin(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            rows = (
                await s.execute(
                    select(
                        FraudFlag.id, FraudFlag.cycle, FraudFlag.kind, FraudFlag.detail
                    )
                    .where(
                        FraudFlag.country_id == info.id, FraudFlag.reviewed.is_(False)
                    )
                    .order_by(FraudFlag.id.desc())
                    .limit(min(limit, 20))
                )
            ).all()
        await reply(
            ctx,
            "\n".join(
                f"`#{i}` cycle {c} {k}: {msgspec.to_builtins(d)}" for i, c, k, d in rows
            )
            or "No unreviewed flags.",
        )
